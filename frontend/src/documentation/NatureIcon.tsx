import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { DocumentationNature } from '../apiClient'

// Pictogrammes de l'espace Documentation (ticket ecd59686) : la nature d'un document se
// comprend d'un coup d'œil, dans l'arborescence comme dans toute liste de documents.
// Dessinés comme les icônes des boutons (trait, couleur du texte), une teinte par nature.
// « Local au thème » (epic Thèmes) : une entrée de plus dans `SHAPES`.

type Shape = DocumentationNature | 'directory' | 'virtual' | 'theme_local'

const PAGE = <path d="M11.5 2.5H5v14h9.5V5.5zM11.5 2.5v3h3" />

const SHAPES: Record<Shape, ReactNode> = {
  // Une page et ses lignes : un texte rédigé ici.
  local: (
    <>
      {PAGE}
      <path d="M7.5 9.5h4.5M7.5 12.5h4.5" />
    </>
  ),
  // Deux pages l'une sur l'autre : la copie d'un original.
  raw_copy: (
    <>
      <path d="M7 5.5h6.5l2 2v9H7z" />
      <path d="M4 13.5V2.5h6.5" />
    </>
  ),
  // Une flèche qui sort d'un cadre : un site ouvert ailleurs.
  link: (
    <>
      <path d="M8 4.5H3.5v11h11V11" />
      <path d="M11 3.5h4.5V8M15.5 3.5L9 10" />
    </>
  ),
  directory: <path d="M2.5 15.5v-11h5l1.5 2h7.5v9z" />,
  // Le même dossier, en pointillé : son contenu vit ailleurs, il est seulement montré ici.
  virtual: <path d="M2.5 15.5v-11h5l1.5 2h7.5v9z" strokeDasharray="2.4 2.2" />,
  // Une page qui porte un dossier : un document rangé dans le répertoire d'un thème
  // (epic Thèmes, ticket eae7f3df).
  theme_local: (
    <>
      {PAGE}
      <path d="M7 14v-4.5h2l1 1.25h2.5V14z" />
    </>
  ),
}

function Pictogram({ shape, label }: { shape: Shape; label: string | null }) {
  return (
    <svg
      className={`icon doc-nature doc-nature-${shape}`}
      viewBox="0 0 19 19"
      width="16"
      height="16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      focusable="false"
      {...(label === null ? { 'aria-hidden': true } : { role: 'img', 'aria-label': label })}
    >
      {label === null ? null : <title>{label}</title>}
      {SHAPES[shape]}
    </svg>
  )
}

/**
 * Le pictogramme d'une nature de document, nommé pour un lecteur d'écran et au survol.
 * `decorative` : à côté d'un libellé qui dit déjà la nature (bouton de filtre).
 */
export function NatureIcon({ nature, decorative = false }: { nature: DocumentationNature; decorative?: boolean }) {
  const { t } = useTranslation()
  return <Pictogram shape={nature} label={decorative ? null : t(`documentationNature.${nature}`)} />
}

/**
 * Un document local à un thème (epic Thèmes, ticket eae7f3df) : il vit dans le répertoire
 * du thème, pas dans la Documentation — c'est ce qui le distingue d'un document référencé.
 */
export function ThemeLocalIcon({ decorative = false }: { decorative?: boolean }) {
  const { t } = useTranslation()
  return <Pictogram shape="theme_local" label={decorative ? null : t('themeLocalDocument')} />
}

/**
 * Le dossier d'un répertoire : décoratif, la ligne dit déjà ce qu'elle est. `virtual` : un
 * répertoire virtuel (ticket cdebc9cc), en pointillé et nommé — c'est ce qui le distingue.
 */
export function DirectoryIcon({ virtual = false }: { virtual?: boolean }) {
  const { t } = useTranslation()
  return virtual ? (
    <Pictogram shape="virtual" label={t('documentationVirtualDirectory')} />
  ) : (
    <Pictogram shape="directory" label={null} />
  )
}
