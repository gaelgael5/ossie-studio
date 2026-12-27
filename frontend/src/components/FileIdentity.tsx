import { createContext, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import type { FileLabel } from '../apiClient'

// Une ligne de fichier de la page Publier (ticket 7027bd01, epic « Publication
// compréhensible ») : d'abord le nom de l'élément, bien visible, puis son type et son état,
// puis le chemin en petit. Sans nom connu, le chemin prend sa place. La même présentation
// sert au tableau de la validation et à l'arbre du brouillon.

/** Les noms des fichiers du brouillon, par chemin : l'arbre les lit où qu'il soit dessiné
 * (un bloc, une source), et montre les chemins tant qu'ils ne sont pas arrivés. */
export const DraftLabels = createContext<Readonly<Record<string, FileLabel>>>({})

/** Le type affiché : celui de l'objet (« Application »), sinon le genre du fichier. */
function typeText(t: TFunction, label: FileLabel | undefined): string {
  if (label?.type_name) return label.type_name
  if (!label?.kind) return ''
  const kind = label.kind
  return t([`fileKind.${kind}`, `gsType.${kind}`], { defaultValue: '' })
}

/** `open` : rend le nom cliquable (lien vers le document, bouton de fusion) ; `state` : la
 * pastille de l'état dans le brouillon ; `unnamed` : le chemin, présenté autrement que tel
 * quel quand il prend la place du nom. */
export function FileIdentity({
  path,
  label,
  open,
  state,
  unnamed,
  children,
}: {
  path: string
  label: FileLabel | undefined
  open: (name: ReactNode) => ReactNode
  state: ReactNode
  unnamed?: ReactNode
  children?: ReactNode
}) {
  const { t } = useTranslation()
  const type = typeText(t, label)
  const name = label?.name
  return (
    <div className="file-identity">
      <span className="file-identity-name">
        {open(name ? <strong>{name}</strong> : (unnamed ?? <code>{path}</code>))}
      </span>
      <span className="file-identity-meta">
        {type ? (
          <>
            <span>{type}</span>
            <span aria-hidden="true">·</span>
          </>
        ) : null}
        {state}
        {children}
      </span>
      {name ? <code className="file-identity-path">{path}</code> : null}
    </div>
  )
}
