// Une icône pleine d'un référentiel d'icônes, dans sa couleur (ticket 65cacaec) : le
// tracé passe par l'attribut `d` d'un <path>, jamais du HTML injecté. Ici (et non dans
// la cartographie) parce que la property grid, générique, l'affiche aussi (ticket
// 10283112).

export function ValueIcon({ svg, color, label, size = 18 }: { svg: string; color: string; label: string; size?: number }) {
  return (
    <svg
      className="carto-value-icon"
      viewBox="0 0 24 24"
      width={size}
      height={size}
      fill={color}
      fillRule="evenodd"
      role="img"
      aria-label={label}
    >
      <title>{label}</title>
      <path d={svg} />
    </svg>
  )
}
