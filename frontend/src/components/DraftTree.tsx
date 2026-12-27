import { type ReactNode, useContext, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { RevertButton } from './DraftRevert'
import { DraftLabels, FileIdentity } from './FileIdentity'

// Fichiers du brouillon en arbre de répertoires (ticket 8810604c, Gael : « regrouper
// par répertoire et mettre la liste en arborescence »). Un import de 200 objets
// faisait de « Publier mon brouillon » une liste plate de 200 lignes.
// Une ligne montre le nom de l'élément, son type et son état, puis son chemin (ticket
// 7027bd01) ; l'arbre garde son rangement, par répertoire et par chemin.

export interface DraftFile {
  path: string
  state: string
}

export interface DirNode {
  /** Nom du répertoire : un seul segment. La fusion des répertoires à un seul
   * sous-répertoire (« objets/composant-applicatif ») cachait les niveaux, elle est
   * retirée (bug 3a451428, Gael : « je ne vois pas les sous-répertoires »). */
  name: string
  /** Chemin complet du répertoire, clé stable. */
  path: string
  dirs: DirNode[]
  files: DraftFile[]
}

/** Au-delà, un répertoire est replié à l'ouverture : ses fichiers ne noient pas la liste. */
export const FOLDED_ABOVE = 20

/** `base` : répertoire déjà nommé par le bloc qui contient l'arbre, retiré des
 * chemins affichés (ticket 9774a263) ; les fichiers gardent leur chemin complet. */
export function buildTree(files: readonly DraftFile[], base = ''): DirNode {
  const root: DirNode = { name: '', path: base, dirs: [], files: [] }
  for (const file of files) {
    const parts = (base && file.path.startsWith(`${base}/`) ? file.path.slice(base.length + 1) : file.path).split('/')
    let node = root
    for (const part of parts.slice(0, -1)) {
      const path = node.path ? `${node.path}/${part}` : part
      let next = node.dirs.find((d) => d.path === path)
      if (!next) {
        next = { name: part, path, dirs: [], files: [] }
        node.dirs.push(next)
      }
      node = next
    }
    node.files.push(file)
  }
  return sorted(root)
}

function sorted(node: DirNode): DirNode {
  return {
    ...node,
    dirs: node.dirs.map(sorted).sort((a, b) => a.name.localeCompare(b.name)),
    files: [...node.files].sort((a, b) => a.path.localeCompare(b.path)),
  }
}

function allFiles(node: DirNode): DraftFile[] {
  return [...node.files, ...node.dirs.flatMap(allFiles)]
}

function basename(path: string): string {
  return path.slice(path.lastIndexOf('/') + 1)
}

export function DraftTree({
  files,
  conflicts,
  onOpen,
  base = '',
  label,
  renderFile,
  revertDirs = true,
}: {
  files: readonly DraftFile[]
  conflicts: ReadonlySet<string>
  onOpen: (path: string) => void
  base?: string
  label?: string
  /** Contenu d'une feuille à la place du nom de fichier (objets raw : titre, fichier
   * lié à l'explorateur, ticket 3a451428). */
  renderFile?: RenderFile
  /** Faux quand les répertoires de l'arbre ne sont pas ceux du dépôt (objets raw rangés
   *  par dossier de l'explorateur) : pas d'« Annuler » sur un dossier (ticket 0016cb80). */
  revertDirs?: boolean
}) {
  const { t } = useTranslation()
  const root = buildTree(files, base)
  return (
    <ul className="draft-tree" aria-label={label ?? t('draftTreeLabel')}>
      <Children node={root} conflicts={conflicts} onOpen={onOpen} renderFile={renderFile} revertDirs={revertDirs} />
    </ul>
  )
}

export type RenderFile = (file: DraftFile) => ReactNode

type NodeProps = {
  node: DirNode
  conflicts: ReadonlySet<string>
  onOpen: (path: string) => void
  renderFile?: RenderFile
  revertDirs: boolean
}

function Children({ node, conflicts, onOpen, renderFile, revertDirs }: NodeProps) {
  const { t } = useTranslation()
  const labels = useContext(DraftLabels)
  return (
    <>
      {node.dirs.map((d) => (
        <Dir key={d.path} node={d} conflicts={conflicts} onOpen={onOpen} renderFile={renderFile} revertDirs={revertDirs} />
      ))}
      {node.files.map((f) =>
        renderFile ? (
          <li key={f.path} className="draft-tree-file row">
            {renderFile(f)}
          </li>
        ) : (
        <li key={f.path} className="draft-tree-file row">
          <FileIdentity
            path={f.path}
            label={labels[f.path]}
            open={(name) => (
              <button type="button" className="btn-link" title={f.path} onClick={() => onOpen(f.path)}>
                {name}
              </button>
            )}
            state={<span className="pill">{t(`draftState_${f.state}`)}</span>}
            // Les répertoires sont déjà dans l'arbre : le nom du fichier ressort du chemin.
            unnamed={
              <>
                <span className="mono small muted">{f.path.slice(0, -basename(f.path).length)}</span>
                <code>{basename(f.path)}</code>
              </>
            }
          >
            {conflicts.has(f.path) ? <span className="badge-warn">{t('publishConflict')}</span> : null}
          </FileIdentity>
          <RevertButton selection={{ paths: [f.path] }} name={basename(f.path)} />
        </li>
        ),
      )}
    </>
  )
}

function Dir({ node, conflicts, onOpen, renderFile, revertDirs }: NodeProps) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(node.files.length <= FOLDED_ABOVE)
  return (
    <li className="draft-tree-dir">
      <div className="row draft-tree-head">
      <button
        type="button"
        className="draft-tree-toggle row"
        aria-expanded={open}
        aria-label={t(open ? 'draftTreeFold' : 'draftTreeUnfold', { name: node.name })}
        onClick={() => setOpen(!open)}
      >
        <span className="draft-tree-caret" aria-hidden="true">
          {open ? '▾' : '▸'}
        </span>
        <code className="draft-tree-name">{node.name}/</code>
        <Summary files={allFiles(node)} conflicts={conflicts} />
      </button>
      {revertDirs ? <RevertButton selection={{ prefixes: [`${node.path}/`] }} name={`${node.name}/`} /> : null}
      </div>
      {open ? (
        <ul>
          <Children node={node} conflicts={conflicts} onOpen={onOpen} renderFile={renderFile} revertDirs={revertDirs} />
        </ul>
      ) : null}
    </li>
  )
}

/** Nombre de fichiers, décompte par état, et conflit (visible même replié). */
function Summary({ files, conflicts }: { files: readonly DraftFile[]; conflicts: ReadonlySet<string> }) {
  const { t } = useTranslation()
  const counts = new Map<string, number>()
  for (const f of files) counts.set(f.state, (counts.get(f.state) ?? 0) + 1)
  const conflicted = files.some((f) => conflicts.has(f.path))
  return (
    <>
      <span className="muted small">
        {t('draftTreeCount', { count: files.length })}
        {[...counts.entries()]
          .sort(([a], [b]) => a.localeCompare(b))
          .map(([state, n]) => ` · ${n} ${t(`draftState_${state}`)}`)
          .join('')}
      </span>
      {conflicted ? <span className="badge-warn">{t('publishConflict')}</span> : null}
    </>
  )
}

// Blocs de l'écran de publication (ticket 9774a263, Gael : « couper l'arbre en
// blocs avec chacun son arbre ; quand tu ouvres la page chaque bloc est
// collapsé »), d'après le premier répertoire du chemin.
// Un bloc peut vivre sous le répertoire d'un autre : le chemin va au bloc du répertoire le
// plus long qui le contient. `hint` : une phrase en tête du bloc déplié.
const BLOCKS: readonly { key: string; dir: string | null; hint?: string }[] = [
  { key: 'cartographie', dir: 'cartographie' },
  // Fiches des producteurs de contenu (epic bc81f597, ticket cae6084d) : produites par la
  // publication, regroupées à part des changements saisis.
  { key: 'fiches', dir: 'cartographie/generated', hint: 'draftBlockHint_fiches' },
  { key: 'contrats', dir: 'contrats' },
  // Contrats d'import (ticket 7b164d3f) : `contrats-imports/<clé>/`, hors de l'espace Contrats.
  { key: 'contrats-imports', dir: 'contrats-imports' },
  // Définitions d'entreprise (ticket 2b3be079) : `definitions/<clé>.yaml`.
  { key: 'definitions', dir: 'definitions' },
  // Espace Documentation (enabler e51e0eab) : `documentation/<chemin>/<slug>.md`.
  { key: 'documentation', dir: 'documentation' },
  { key: 'domaines', dir: 'domaines' },
  { key: 'governance', dir: 'governance' },
  { key: 'referentiels', dir: 'referentiels' },
  { key: 'sources', dir: 'sources' },
  // Thèmes (enabler c652580c) : `themes/<slug>/manifest.yaml` et ses documents locaux.
  { key: 'themes', dir: 'themes' },
  { key: 'other', dir: null },
]

export function DraftBlocks({
  files,
  conflicts,
  onOpen,
  content,
}: {
  files: readonly DraftFile[]
  conflicts: ReadonlySet<string>
  onOpen: (path: string) => void
  /** Contenu propre d'un bloc à la place de son arbre, rendu à l'ouverture
   * seulement (ticket 173c6ed6 : la vue par source des « Sources ») ; reçoit
   * l'arbre, comme repli. */
  content?: Partial<Record<string, (tree: ReactNode) => ReactNode>>
}) {
  // Un fichier à la racine du dépôt, ou sous un répertoire non listé : « Autres ».
  const blockOf = (path: string) => {
    let found: { key: string; dir: string | null } | undefined
    for (const b of BLOCKS)
      if (b.dir !== null && path.startsWith(`${b.dir}/`) && (!found?.dir || b.dir.length > found.dir.length)) found = b
    return found?.key ?? 'other'
  }
  return (
    <div className="stack stack-tight draft-blocks">
      {BLOCKS.map((b) => {
        const mine = files.filter((f) => blockOf(f.path) === b.key)
        return mine.length > 0 ? (
          <Block
            key={b.key}
            name={b.key}
            dir={b.dir ?? ''}
            hint={b.hint}
            files={mine}
            conflicts={conflicts}
            onOpen={onOpen}
            content={content?.[b.key]}
          />
        ) : null
      })}
    </div>
  )
}

function Block({
  name,
  dir,
  hint,
  files,
  conflicts,
  onOpen,
  content,
}: {
  name: string
  dir: string
  hint?: string
  files: readonly DraftFile[]
  conflicts: ReadonlySet<string>
  onOpen: (path: string) => void
  content?: (tree: ReactNode) => ReactNode
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const title = t(`draftBlock_${name}`)
  return (
    <section className="panel draft-block">
      <div className="row draft-tree-head">
      <button
        type="button"
        className="draft-tree-toggle draft-block-head row"
        aria-expanded={open}
        aria-label={t(open ? 'draftTreeFold' : 'draftTreeUnfold', { name: title })}
        onClick={() => setOpen(!open)}
      >
        <span className="draft-tree-caret" aria-hidden="true">
          {open ? '▾' : '▸'}
        </span>
        <span className="draft-block-title">{title}</span>
        <Summary files={files} conflicts={conflicts} />
      </button>
      <RevertButton selection={dir ? { prefixes: [`${dir}/`] } : { paths: files.map((f) => f.path) }} name={title} />
      </div>
      {open && hint ? <p className="muted small">{t(hint)}</p> : null}
      {open
        ? (() => {
            const tree = <DraftTree files={files} conflicts={conflicts} onOpen={onOpen} base={dir} label={title} />
            return content ? <div className="draft-block-body">{content(tree)}</div> : tree
          })()
        : null}
    </section>
  )
}
