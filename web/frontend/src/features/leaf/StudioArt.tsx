/** 插图使用当前容器坐标绘制，唱片与封套分别成组。 */
export function StudioArt() {
  return (
    <svg className="studio-art" aria-hidden="true" viewBox="0 0 330 164" fill="none">
      <defs>
        <linearGradient id="vinyl" x1="0" y1="0" x2="1" y2=".8">
          <stop stopColor="#211724" />
          <stop offset=".29" stopColor="#594352" />
          <stop offset=".46" stopColor="#231824" />
          <stop offset=".68" stopColor="#231727" />
          <stop offset=".84" stopColor="#473442" />
          <stop offset="1" stopColor="#211422" />
        </linearGradient>
        <linearGradient id="jacket" x1=".1" x2=".84" y1=".1" y2=".95">
          <stop stopColor="#aa4269" />
          <stop offset="1" stopColor="#701a42" />
        </linearGradient>
        <clipPath id="sleeve">
          <rect width="136" height="136" rx="3" />
        </clipPath>
      </defs>
      <g transform="translate(210 80)">
        <circle cy="7" r="65" fill="#6c3a44" opacity=".13" />
        <circle r="66" fill="url(#vinyl)" stroke="#302330" strokeWidth="2" />
        {Array.from({ length: 22 }, (_, i) => (
          <circle
            key={i}
            r={25 + i * 1.84}
            stroke="#efcfb6"
            strokeWidth={i % 6 === 0 ? 1 : 0.45}
            opacity=".28"
          />
        ))}
        <circle r="22" fill="#fdc699" />
        <circle r="16" stroke="#943553" strokeDasharray="1 2" />
        <circle r="5" fill="#8d3156" />
        <circle r="2" fill="#fae9cf" />
      </g>
      <g transform="translate(62 19) rotate(-7 68 68)" clipPath="url(#sleeve)">
        <rect width="136" height="136" fill="url(#jacket)" />
        <circle cx="94" cy="48" r="21" fill="#ffd59b" />
        <path d="M-2 87Q32 46 77 71T138 55V137H-2" fill="#cc6170" />
        <path d="M-2 94 Q44 90 75 74T138 82V140H-2" fill="#f5957c" />
        <path d="M-2 73Q31 69 77 101T138 94V138H-2" fill="#702442" />
        {Array.from({ length: 18 }, (_, i) => (
          <path
            key={i}
            d={
              'M-5 ' +
              (77 + i * 3.3) +
              ' Q31 ' +
              (70 + i * 3.5) +
              ' 77 ' +
              (104 + i * 2.4) +
              ' T140 ' +
              (94 + i * 3.8)
            }
            stroke="#ffd19a"
            strokeWidth=".72"
            opacity=".9"
          />
        ))}
        <text x="11" y="30" fill="#fff2d7" fontFamily="var(--font-brand)" fontSize="21">
          Leaf
        </text>
        <path d="M12 39h31m-31 4h18" stroke="#ffcfb9" />
        <path d="M4 0v136" stroke="white" opacity=".18" />
      </g>
      <path
        stroke="#a95968"
        strokeWidth="1.4"
        d="m284 18 2 9 9 2-9 2-2 9-2-9-9-2 9-2Z M299 8v10m-5-5h10M31 97v16m-8-8h16"
      />
    </svg>
  );
}
