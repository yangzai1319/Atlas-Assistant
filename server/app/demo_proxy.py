"""Only this service knows the model credential. Listen on a private Unix socket."""
import os
import httpx
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import StreamingResponse

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.post("/v1/responses")
@app.post("/v1/responses/compact")
async def respond(request: Request):
    data = await request.json()
    if not isinstance(data, dict) or data.get("model") != os.environ["ATLAS_MODEL"]:
        raise HTTPException(403)
    headers = {"Authorization": "Bearer " + os.environ["MAGPIE_API_KEY"]}
    client = httpx.AsyncClient(timeout=300, trust_env=False)
    try:
        upstream = await client.send(client.build_request(
            "POST", "http://magpie:3425" + request.url.path, headers=headers, json=data), stream=True)
    except BaseException:
        await client.aclose()
        raise

    async def body():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()
    return StreamingResponse(body(), status_code=upstream.status_code,
                             media_type=upstream.headers.get("content-type", "text/event-stream"))
