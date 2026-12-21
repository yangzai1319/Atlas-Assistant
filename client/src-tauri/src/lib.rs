use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::path::PathBuf;
use tauri::{AppHandle, Emitter};
use tokio::io::{AsyncReadExt, AsyncWriteExt};

#[derive(Debug, Serialize)]
struct DeviceRuntimeInfo {
    os: String,
    arch: String,
    family: String,
    native_tauri: bool,
}

#[derive(Debug, Serialize, Clone)]
struct UploadProgressEvent {
    upload_id: String,
    filename: String,
    chunk_index: usize,
    total_chunks: usize,
    bytes_sent: u64,
    total_bytes: u64,
}

#[derive(Debug, Deserialize)]
struct InitUploadResponse {
    upload: UploadSessionDto,
}

#[derive(Debug, Deserialize)]
struct UploadSessionDto {
    upload_id: String,
}

#[tauri::command]
fn get_device_runtime_info() -> DeviceRuntimeInfo {
    DeviceRuntimeInfo {
        os: std::env::consts::OS.to_string(),
        arch: std::env::consts::ARCH.to_string(),
        family: std::env::consts::FAMILY.to_string(),
        native_tauri: true,
    }
}

/// Native Rust chunked file uploader: streams arbitrary-size local files/videos directly
/// from disk without loading the full binary into WebView JS memory.
#[tauri::command]
async fn upload_file_chunked(
    app: AppHandle,
    server_url: String,
    token: String,
    file_path: String,
    chunk_size_bytes: Option<usize>,
) -> Result<serde_json::Value, String> {
    let path = PathBuf::from(&file_path);
    let metadata = tokio::fs::metadata(&path)
        .await
        .map_err(|e| format!("无法读取本地文件元数据: {e}"))?;
    let total_size = metadata.len();
    let filename = path
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("upload.bin")
        .to_string();

    let chunk_size = chunk_size_bytes.unwrap_or(2 * 1024 * 1024).clamp(64 * 1024, 6 * 1024 * 1024);
    let total_chunks = ((total_size as usize).max(1) + chunk_size - 1) / chunk_size;

    // Pass 1: streaming SHA-256 checksum
    let mut hasher = Sha256::new();
    {
        let mut f = tokio::fs::File::open(&path)
            .await
            .map_err(|e| format!("打开本地文件失败: {e}"))?;
        let mut buf = vec![0u8; 256 * 1024];
        loop {
            let n = f.read(&mut buf).await.map_err(|e| format!("读取失败: {e}"))?;
            if n == 0 {
                break;
            }
            hasher.update(&buf[..n]);
        }
    }
    let sha256_hex = hex::encode(hasher.finalize());

    let base = server_url.trim_end_matches('/');
    let client = reqwest::Client::new();
    let auth_header = format!("Bearer {token}");

    let init_resp = client
        .post(format!("{base}/api/v1/media/uploads/init"))
        .header("Authorization", &auth_header)
        .json(&serde_json::json!({
            "filename": filename,
            "total_size": total_size,
            "total_chunks": total_chunks,
            "expected_sha256": sha256_hex,
        }))
        .send()
        .await
        .map_err(|e| format!("初始化分片上传失败: {e}"))?;

    if !init_resp.status().is_success() {
        return Err(format!("初始化分片失败: HTTP {}", init_resp.status()));
    }
    let init_data: InitUploadResponse = init_resp
        .json()
        .await
        .map_err(|e| format!("解析初始化响应失败: {e}"))?;
    let upload_id = init_data.upload.upload_id;

    // Pass 2: upload chunks sequentially with progress events
    let mut f = tokio::fs::File::open(&path)
        .await
        .map_err(|e| format!("重新打开文件失败: {e}"))?;
    let mut bytes_sent: u64 = 0;

    for chunk_index in 0..total_chunks {
        let mut chunk_buf = vec![0u8; chunk_size];
        let mut filled = 0;
        while filled < chunk_size {
            let n = f
                .read(&mut chunk_buf[filled..])
                .await
                .map_err(|e| format!("读取分片失败: {e}"))?;
            if n == 0 {
                break;
            }
            filled += n;
        }
        chunk_buf.truncate(filled);
        bytes_sent += filled as u64;

        let put_resp = client
            .put(format!("{base}/api/v1/media/uploads/{upload_id}/chunks/{chunk_index}"))
            .header("Authorization", &auth_header)
            .body(chunk_buf)
            .send()
            .await
            .map_err(|e| format!("上传分片 {chunk_index} 失败: {e}"))?;

        if !put_resp.status().is_success() {
            return Err(format!("上传分片 {chunk_index} 返回 HTTP {}", put_resp.status()));
        }

        let _ = app.emit(
            "atlas://upload-progress",
            UploadProgressEvent {
                upload_id: upload_id.clone(),
                filename: filename.clone(),
                chunk_index: chunk_index + 1,
                total_chunks,
                bytes_sent,
                total_bytes: total_size,
            },
        );
    }

    let complete_resp = client
        .post(format!("{base}/api/v1/media/uploads/{upload_id}/complete?sync_parse=true"))
        .header("Authorization", &auth_header)
        .send()
        .await
        .map_err(|e| format!("完成上传失败: {e}"))?;

    if !complete_resp.status().is_success() {
        return Err(format!("合并校验分片失败: HTTP {}", complete_resp.status()));
    }

    complete_resp
        .json::<serde_json::Value>()
        .await
        .map_err(|e| format!("解析媒体资产响应失败: {e}"))
}

/// Native Rust streaming download saving any media/simulation file directly to user disk.
#[tauri::command]
async fn download_media_to_local(
    server_url: String,
    token: String,
    asset_id: String,
    target_path: String,
) -> Result<u64, String> {
    let base = server_url.trim_end_matches('/');
    let client = reqwest::Client::new();
    let mut resp = client
        .get(format!("{base}/api/v1/media/{asset_id}/stream?prefer_preview=false"))
        .header("Authorization", format!("Bearer {token}"))
        .send()
        .await
        .map_err(|e| format!("下载请求失败: {e}"))?;

    if !resp.status().is_success() {
        return Err(format!("下载失败: HTTP {}", resp.status()));
    }

    let mut file = tokio::fs::File::create(&target_path)
        .await
        .map_err(|e| format!("创建目标文件失败: {e}"))?;
    let mut total: u64 = 0;
    while let Some(chunk) = resp.chunk().await.map_err(|e| format!("读取流失败: {e}"))? {
        file.write_all(&chunk)
            .await
            .map_err(|e| format!("写入本地文件失败: {e}"))?;
        total += chunk.len() as u64;
    }
    file.flush().await.map_err(|e| format!("刷盘失败: {e}"))?;
    Ok(total)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_fs::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_opener::init())
        .invoke_handler(tauri::generate_handler![
            get_device_runtime_info,
            upload_file_chunked,
            download_media_to_local
        ])
        .run(tauri::generate_context!())
        .expect("error while running Atlas Assistant Tauri runtime");
}
