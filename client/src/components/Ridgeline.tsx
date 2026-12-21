// Contour lines follow the same profile from the ridge to the page margin.
import { memo } from "react";

export const Ridgeline = memo(function Ridgeline() {
  return <svg viewBox="0 0 470 108" className="ridgeline" fill="none" aria-hidden="true">
    <circle cx="318" cy="33" r="22" fill="var(--sun)"/>
    {[
      "M32 97 C95 93 134 67 163 70 S195 66 227 50 S266 48 294 59 S335 67 371 48 Q400 31 495 103",
      "M6 103 C69 92 91 74 127 82 S191 87 213 76 S248 72 277 59 S303 50 337 64 S386 67 414 75 Q437 83 488 100",
      "M77 105 C137 101 160 93 202 94 S270 69 300 76 S335 83 364 72 S389 66 414 76 Q445 91 475 105"
    ].map((path, i) => <g key={i} opacity={[0.44, 0.68, 0.88][i]}>
      {Array.from({length: 14}, (_, n) => <path key={n} d={path} stroke="currentColor" strokeWidth=".75"
        vectorEffect="non-scaling-stroke"
        transform={"translate(" + (n * (i === 1 ? -.72 : .5)) + " " + (n * 6.6) + ") scale(1 " + (1 - n * .061) + ")"}/>)}
    </g>)}
  </svg>;
});
