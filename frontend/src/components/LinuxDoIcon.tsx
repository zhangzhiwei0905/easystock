import { useId } from "react";

/** Linux.do 圆形三色标志矢量图标（黑/白/琥珀黄，兼容深浅色边框）。 */
export default function LinuxDoIcon({ size = 18 }: { size?: number }) {
  const clipId = useId();
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 100 100"
      aria-hidden="true"
      className="shrink-0 rounded-full border border-[var(--color-line)]"
    >
      <defs>
        <clipPath id={clipId}>
          <circle cx="50" cy="50" r="46" />
        </clipPath>
      </defs>
      <circle cx="50" cy="50" r="48" fill="#ffffff" />
      <g clipPath={`url(#${clipId})`}>
        <rect x="0" y="0" width="100" height="31" fill="#1c1c1e" />
        <rect x="0" y="31" width="100" height="38" fill="#ffffff" />
        <rect x="0" y="69" width="100" height="31" fill="#ffb003" />
      </g>
    </svg>
  );
}
