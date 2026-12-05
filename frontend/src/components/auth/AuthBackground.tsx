/** Decorative vector scene inspired by the reference; no background image files. */
const horizon = 600;
const samples = Array.from({ length: 65 }, (_, i) => i / 64);
const columns = Array.from({ length: 30 }, (_, i) => i / 29);
const rows = Array.from({ length: 15 }, (_, i) => i / 14);
function wavePoint(t: number, depth: number) {
  const height = 230 * (1 - t) ** 2 + 46 * Math.exp(-(((t - 0.47) / 0.14) ** 2));
  const x = 760 - 850 * (1 - t) ** 1.5 + 18 * Math.sin(depth * Math.PI) * (1 - t);
  return `${x.toFixed(1)},${(horizon - height * depth).toFixed(1)}`;
}
const waveRows = rows.map(depth => samples.map(t => wavePoint(t, depth)).join(" "));
const waveColumns = columns.map(t => rows.map(depth => wavePoint(t, depth)).join(" "));
const crest = samples.map(t => wavePoint(t, 1)).join(" ");
const floorRays = Array.from({ length: 33 }, (_, i) => -1000 + i * 112);
const floorRows = Array.from({ length: 16 }, (_, i) => horizon + 300 * ((i + 1) / 16) ** 2);
const sparks = Array.from({ length: 36 }, (_, i) => ({
  x: (i * 197 + 43) % 1600, y: 150 + (i * 83) % 410,
  radius: i % 7 === 0 ? 2.4 : 1, opacity: 0.2 + (i % 5) * 0.12,
}));

export function AuthBackground() {
  return <div className="auth-background" aria-hidden="true">
    <svg className="auth-background-lines" viewBox="0 0 1600 900" preserveAspectRatio="xMidYMid slice" focusable="false">
      <defs>
        <linearGradient id="auth-mesh-color" x1="0" y1="0" x2="1" y2="0">
          <stop stopColor="#0edaff" /><stop offset=".36" stopColor="#507dff" />
          <stop offset=".5" stopColor="#ba58ff" /><stop offset=".68" stopColor="#03cefa" /><stop offset="1" stopColor="#03cefa" stopOpacity="0" />
        </linearGradient>
        <linearGradient id="auth-floor-color" gradientUnits="userSpaceOnUse" x1="0" y1="600" x2="0" y2="900">
          <stop stopColor="#06dfff" stopOpacity=".18" /><stop offset=".42" stopColor="#1398ed" stopOpacity=".62" /><stop offset="1" stopColor="#4767e9" stopOpacity=".25" />
        </linearGradient>
        <linearGradient id="auth-horizon-color" gradientUnits="userSpaceOnUse" x1="0" y1="600" x2="1600" y2="600"><stop stopColor="#573bff" stopOpacity="0" /><stop offset=".35" stopColor="#02d7ff" /><stop offset=".5" stopColor="#6cf8ff" /><stop offset=".7" stopColor="#0acfff" /><stop offset="1" stopColor="#9c42f5" stopOpacity="0" /></linearGradient>
        <radialGradient id="auth-horizon-glow"><stop stopColor="#04ddff" stopOpacity=".5" /><stop offset=".4" stopColor="#027ccc" stopOpacity=".22" /><stop offset="1" stopColor="#014689" stopOpacity="0" /></radialGradient>
        <g id="auth-wave-mesh" fill="none" stroke="url(#auth-mesh-color)" strokeWidth="1" opacity=".65">
          {waveRows.map((points, i) => <polyline key={`row-${i}`} points={points} />)}
          {waveColumns.map((points, i) => <polyline key={`column-${i}`} points={points} />)}
          <polyline className="auth-wave-crest" points={crest} strokeWidth="2.2" />
        </g>
        <g id="auth-circuit" fill="none" stroke="#07c9ed" strokeWidth="2.5">
          <path d="M0 143 H96 L159 78 H260 L311 28 M0 100 H88 L135 54 H213 M0 65 H60 L96 28 H251 L279 0" />
          <path d="M0 145 H96 L159 80 H260 L311 30" stroke="#0a4871" strokeWidth="7" opacity=".3" />
          <g className="auth-circuit-nodes" fill="#67f4ff" stroke="none"><circle cx="311" cy="28" r="4.5" /><circle cx="213" cy="54" r="3.5" /></g>
        </g>
      </defs>
      <ellipse cx="800" cy="600" rx="680" ry="300" fill="url(#auth-horizon-glow)" />
      <g fill="#26dcff">{sparks.map((spark, i) => <circle key={i} cx={spark.x} cy={spark.y} r={spark.radius} opacity={spark.opacity} />)}</g>
      <g fill="none" stroke="url(#auth-floor-color)" strokeWidth="1.1">
        {floorRays.map(x => <path key={x} d={`M800 ${horizon} L${x} 900`} />)}
        {floorRows.map(y => <path key={y} d={`M0 ${y.toFixed(1)} H1600`} />)}
      </g>
      <use href="#auth-wave-mesh" />
      <use href="#auth-wave-mesh" transform="translate(1600 138) scale(-1 .77)" />
      <path className="auth-horizon-line" d="M0 600 H1600" stroke="url(#auth-horizon-color)" strokeWidth="2" />
      <use href="#auth-circuit" />
      <use href="#auth-circuit" transform="translate(1600 900) rotate(180)" />
    </svg>
    <span className="auth-diagonal-divider">
      <svg className="auth-divider-circuit" viewBox="0 0 100 140" fill="none" focusable="false">
        <path className="auth-divider-trace" d="M98 12 H72 L51 33 H13 M98 26 H80 L59 47 H36 M98 108 H65 L44 129 H7" />
        <path className="auth-divider-accent" d="M98 65 H87 M98 75 H83 M98 85 H87" />
        <g className="auth-divider-terminals"><circle cx="13" cy="33" r="3" /><circle cx="36" cy="47" r="2" /><circle cx="7" cy="129" r="3" /></g>
      </svg>
      <span className="auth-divider-junction" />
    </span>
  </div>;
}
