export function SlackMark() {
  return (
    <svg className="slack" viewBox="0 0 24 24" aria-hidden="true">
      {['#31bacf', '#29ae83', '#efad3b', '#da275c'].map((fill, i) => (
        <g key={fill} fill={fill} transform={`rotate(${90 * i} 12 12)`}>
          <rect x="1" y="6.7" width="10.4" height="4.65" rx="2.33" />
          <path d="M11.4 5.65H9a2.33 2.33 0 112.4-2.33Z" />
        </g>
      ))}
    </svg>
  );
}
