import type { ReactNode, SelectHTMLAttributes } from 'react'

/**
 * Une liste de la barre du haut. Ce qu'on voit (`face`) est dessiné ici ; la liste du
 * navigateur est posée dessus, transparente. Seule, elle ne sait ni se réduire à une icône ni
 * couper un nom trop long avec « … ». Clavier, lecteur d'écran et téléphone gardent la vraie.
 */
export function BarSelect({
  title,
  face,
  children,
  ...select
}: Omit<SelectHTMLAttributes<HTMLSelectElement>, 'title' | 'className'> & { title: string; face: ReactNode }) {
  return (
    <span className="bar-select" title={title}>
      <select {...select} className="ctx-select">
        {children}
      </select>
      <span className="ctx-select bar-select-face" aria-hidden="true">
        {face}
        <span className="bar-select-arrow">{'▾'}</span>
      </span>
    </span>
  )
}
