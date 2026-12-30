import type { ButtonHTMLAttributes, ReactNode } from 'react'
import { Link } from 'react-router'

// Boutons à icône de toute la solution (ticket 1cca1f06). Avant, des caractères
// (✎, 🗑, ✕, ↑, ↓) dont le rendu dépendait de la police : la corbeille sortait en
// émoji couleur sur Mac, à côté d'un crayon monochrome. Les icônes sont dessinées
// ici, en trait de la couleur du texte, toutes à la même taille.
// Dans une ligne de tableau ou un élément de liste, le style les efface
// légèrement et les rend nettes au survol de la ligne (Gael, 28/11).

export type IconName =
  | 'edit'
  | 'delete'
  | 'up'
  | 'down'
  | 'remove'
  | 'close'
  | 'right'
  | 'left'
  | 'play'
  | 'wand'
  | 'import'
  | 'upload'
  | 'history'
  | 'expand'
  | 'search'
  | 'view'
  | 'center'
  | 'collapse'
  | 'save'
  | 'properties'
  | 'export'
  | 'share'
  | 'snapshots'
  | 'help'
  | 'keyboard'
  | 'legend'
  | 'new-tab'
  | 'attach'
  | 'detach'

const PATHS: Record<IconName, ReactNode> = {
  // Agrandir à toute la surface (zoom d'un bloc du treemap, ticket c35f924c) : quatre coins.
  expand: <path d="M3.5 7.5v-4h4M15.5 7.5v-4h-4M3.5 11.5v4h4M15.5 11.5v4h-4" />,
  // Outils d'un diagramme (DiagramFrame) : chercher un objet (une loupe), recadrer le
  // dessin (les quatre coins et un point au milieu).
  search: (
    <>
      <circle cx="8.5" cy="8.5" r="5" />
      <path d="M12.2 12.2l3.8 3.8" />
    </>
  ),
  // La vue de la branche, dans la barre du haut : un œil.
  view: (
    <>
      <path d="M2 9.5c1.8-3.3 4.4-5 7.5-5s5.7 1.7 7.5 5c-1.8 3.3-4.4 5-7.5 5s-5.7-1.7-7.5-5z" />
      <circle cx="9.5" cy="9.5" r="2.2" />
    </>
  ),
  center: (
    <>
      <path d="M3.5 7.5v-4h4M15.5 7.5v-4h-4M3.5 11.5v4h4M15.5 11.5v4h-4" />
      <circle cx="9.5" cy="9.5" r="1.4" />
    </>
  ),
  // En-tête de la page d'un modèle (ticket fe227f74) : plein écran de travail (les coins
  // rentrent), enregistrer (une disquette), propriétés (deux curseurs), exporter (une flèche
  // qui sort du plateau), exposer (une flèche qui sort d'un cadre), clichés (deux cadres
  // superposés), aide, raccourcis (un clavier).
  collapse: <path d="M7.5 3.5v4h-4M11.5 3.5v4h4M7.5 15.5v-4h-4M11.5 15.5v-4h4" />,
  save: (
    <>
      <path d="M3.5 3.5h9.5l2.5 2.5v9.5h-12z" />
      <path d="M6 3.5v4h6v-4M6 15.5v-5h7v5" />
    </>
  ),
  properties: (
    <>
      <path d="M3.5 6h12M3.5 13h12" />
      <circle cx="7" cy="6" r="1.8" />
      <circle cx="12" cy="13" r="1.8" />
    </>
  ),
  export: (
    <>
      <path d="M9.5 11.5V3M6 6.5l3.5-3.5L13 6.5" />
      <path d="M3.5 11.5v4h12v-4" />
    </>
  ),
  share: (
    <>
      <path d="M8 4H3.5v11.5H15V11" />
      <path d="M10 3.5h5.5V9M15.5 3.5L8.5 10.5" />
    </>
  ),
  // Ouvrir dans un nouvel onglet (bouton double « Ouvrir la fiche », Gael 18/12/2026) : une
  // flèche qui sort d'un cadre, le signe d'usage d'un lien externe.
  'new-tab': (
    <>
      <path d="M8 4H3.5v11.5H15V11" />
      <path d="M10 3.5h5.5V9M15.5 3.5L8.5 10.5" />
    </>
  ),
  // Rattacher à un objet de la cartographie (pages d'un processus, d'une décision, d'une
  // séquence, Gael 18/12/2026) : deux maillons ; détacher : les deux maillons écartés.
  attach: (
    <>
      <path d="M8 11l3-3" />
      <path d="M10 5.5l1.2-1.2a2.8 2.8 0 014 4L14 9.5" />
      <path d="M9 13.5l-1.2 1.2a2.8 2.8 0 01-4-4L5 9.5" />
    </>
  ),
  detach: (
    <>
      <path d="M10 5.5l1.2-1.2a2.8 2.8 0 014 4L14 9.5" />
      <path d="M9 13.5l-1.2 1.2a2.8 2.8 0 01-4-4L5 9.5" />
      <path d="M4 4l2 2M15 15l-2-2" />
    </>
  ),
  snapshots: (
    <>
      <rect x="6" y="3.5" width="9.5" height="9.5" rx="1" />
      <path d="M3.5 6.5v9h9" />
    </>
  ),
  help: (
    <>
      <circle cx="9.5" cy="9.5" r="6.5" />
      <path d="M7.5 7.5a2 2 0 1 1 3 1.7c-.7.4-1 .8-1 1.6M9.5 13v.2" />
    </>
  ),
  keyboard: (
    <>
      <rect x="2.5" y="5" width="14" height="9" rx="1.5" />
      <path d="M5 8h.1M7.5 8h.1M10 8h.1M12.5 8h.1M5.5 11h8" />
    </>
  ),
  // « Légende » du cadre d'un modèle (ticket 87a8eec1) : trois pastilles et leurs libellés,
  // le cartouche lui-même en miniature.
  legend: (
    <>
      <circle cx="5" cy="5" r="1.5" />
      <circle cx="5" cy="9.5" r="1.5" />
      <circle cx="5" cy="14" r="1.5" />
      <path d="M8.5 5h7M8.5 9.5h7M8.5 14h7" />
    </>
  ),
  edit: (
    <>
      <path d="M3 13.5V16h2.5L14 7.5 11.5 5 3 13.5z" />
      <path d="M12.5 4l2.5 2.5" />
    </>
  ),
  delete: (
    <>
      <path d="M3.5 5.5h12" />
      <path d="M7.5 5.5V3.5h4v2" />
      <path d="M5 5.5l.8 10.5h7.4l.8-10.5" />
      <path d="M8 8.5v5M11 8.5v5" />
    </>
  ),
  up: <path d="M9.5 15V4M5 8.5l4.5-4.5 4.5 4.5" />,
  down: <path d="M9.5 4v11M5 10.5l4.5 4.5 4.5-4.5" />,
  remove: <path d="M5.5 5.5l8 8M13.5 5.5l-8 8" />,
  // Flèches de la fenêtre de fusion (feature d727680a).
  right: <path d="M4 9.5h11M10.5 5l4.5 4.5-4.5 4.5" />,
  left: <path d="M15 9.5H4M8.5 5L4 9.5 8.5 14" />,
  close: <path d="M5 5l9 9M14 5l-9 9" />,
  // Actions du sous-onglet Template JSLT d'un import (ticket 91ce0a65).
  play: <path d="M6 4l9 5.5L6 15z" />,
  wand: (
    <>
      <path d="M3.5 15.5l8.5-8.5" />
      <path d="M10.5 5.5l3 3" />
      <path d="M14.5 2.5v2M13.5 3.5h2M16 7v1.5M15.25 7.75h1.5M6 3v1.5M5.25 3.75h1.5" />
    </>
  ),
  import: (
    <>
      <path d="M9.5 3v8.5M6 8l3.5 3.5L13 8" />
      <path d="M3.5 12.5v3h12v-3" />
    </>
  ),
  // Historique des valeurs d'une propriété (ticket 81d9e8be) : une horloge.
  history: (
    <>
      <circle cx="9.5" cy="9.5" r="6.5" />
      <path d="M9.5 5.5v4l2.5 2" />
    </>
  ),
  upload: (
    <>
      <path d="M11 2.5H5v14h9V5.5z" />
      <path d="M11 2.5v3h3" />
      <path d="M9.5 14V9M7.5 11l2-2 2 2" />
    </>
  ),
}

export function Icon({ name }: { name: IconName }) {
  return (
    <svg
      className="icon"
      viewBox="0 0 19 19"
      width="15"
      height="15"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {PATHS[name]}
    </svg>
  )
}

type Props = {
  icon: IconName
  /** Libellé accessible, repris en infobulle. */
  label: string
  /** Variante discrète, sans cadre (titre d'une page, pastille). */
  plain?: boolean
  className?: string
}

function classes(icon: IconName, plain: boolean | undefined, extra: string | undefined) {
  return ['btn-icon', plain ? 'btn-icon-plain' : 'btn btn-sm', icon === 'delete' ? 'btn-icon-danger' : '', extra ?? '']
    .filter(Boolean)
    .join(' ')
}

export function IconButton({
  icon,
  label,
  plain,
  className,
  tooltip,
  ...rest
}: Props & {
  /** Infobulle qui remplace le libellé : la raison d'un bouton désactivé (objet verrouillé,
   * ticket fb3e6ee5). Le libellé accessible reste `label`. */
  tooltip?: string
} & Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'children' | 'aria-label' | 'title'>) {
  return (
    <button type="button" {...rest} className={classes(icon, plain, className)} aria-label={label} title={tooltip ?? label}>
      <Icon name={icon} />
    </button>
  )
}

/** Même bouton, pour une navigation (le crayon qui ouvre une fiche). */
export function IconLink({ icon, label, plain, className, to, tooltip }: Props & { to: string; tooltip?: string }) {
  return (
    <Link to={to} className={classes(icon, plain, className)} aria-label={label} title={tooltip ?? label}>
      <Icon name={icon} />
    </Link>
  )
}
