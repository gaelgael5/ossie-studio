import { useTranslation } from 'react-i18next'
import type { DraftObjectItem } from '../apiClient'
import { DRAFT_CONTENT_PARAM } from '../draftView'
import { useOptionalWorkspace } from '../workspace'

// « Consulter » sur la page de publication (ticket 9ef5b36e, demande de Gael du 9 décembre
// 2026 : « pour tous les DSL il faudrait proposer un bouton pour consulter le document »).
// Chaque document de diagramme que le brouillon modifie ou crée a son bouton ; il ouvre
// l'écran habituel du diagramme dans un nouvel onglet, sur le contenu du brouillon tel qu'il
// sera publié (`?brouillon=1`, même si la vue « Publiée » est choisie). La page de publication
// reste telle quelle dans son onglet. Un genre sans écran dans Ossie n'est pas reconnu ici :
// il n'a pas de bouton. Un document supprimé n'a plus de contenu à consulter.

export type DiagramGenre = 'modele' | 'sequence' | 'processus' | 'decision' | 'classes'

export interface DraftDiagram {
  genre: DiagramGenre
  name: string
  /** L'écran habituel du diagramme (chemin et paramètres). */
  to: string
}

const KEY = '[A-Za-z0-9][A-Za-z0-9_-]*'
const NAME = '[a-z0-9]+(?:-[a-z0-9]+)*'

// Le dossier, les fichiers qui font le document et son écran, par genre. `keyed` : le
// document s'ouvre par sa clé (majuscules), dont le nom de fichier est la forme en minuscules
// (`seq-commande.mmd` ↔ `SEQ-COMMANDE`) ; un modèle s'ouvre par son slug, le nom du fichier.
const CARTOGRAPHIE: { dir: string; genre: DiagramGenre; suffixes: string[]; screen: string; keyed: boolean }[] = [
  { dir: 'modeles', genre: 'modele', suffixes: ['.modele.yaml', '.graphique.yaml', '.extend.yaml'], screen: 'modeles', keyed: false },
  { dir: 'sequences', genre: 'sequence', suffixes: ['.mmd', '.extend.yaml'], screen: 'sequences', keyed: true },
  { dir: 'processus', genre: 'processus', suffixes: ['.bpmn', '.extend.yaml'], screen: 'processus', keyed: true },
  { dir: 'decisions', genre: 'decision', suffixes: ['.dmn', '.extend.yaml'], screen: 'decisions', keyed: true },
]
const CARTO_FILE = new RegExp(`^cartographie/([a-z]+)/(${KEY})(\\..+)$`)
// Diagrammes de classes d'un domaine (epic dfd37035) : celui du domaine entier
// (`<domaine>.class.yaml`), celui d'un dataset (`<domaine>.<dataset>.class.yaml`) et les
// diagrammes ajoutés (`<domaine>.<nom>.diagram.class.yaml`).
const CLASS_FILE = new RegExp(`^domaines/(${NAME})(?:\\.(${NAME}))?(\\.diagram)?\\.class\\.yaml$`)

/** Le document de diagramme dont `path` est un fichier ; null pour tout autre fichier. */
export function diagramOf(path: string): DraftDiagram | null {
  const carto = CARTO_FILE.exec(path)
  if (carto) {
    const [, dir, stem, suffix] = carto
    const kind = CARTOGRAPHIE.find((c) => c.dir === dir && c.suffixes.includes(suffix))
    if (!kind) return null
    const key = kind.keyed ? stem.toUpperCase() : stem
    return { genre: kind.genre, name: key, to: `/cartographie/${kind.screen}/${encodeURIComponent(key)}` }
  }
  const classes = CLASS_FILE.exec(path)
  if (classes) {
    const [, domain, name, added] = classes
    const params = new URLSearchParams({ vue: 'diagramme' })
    if (name) params.set(added ? 'diagramme' : 'dataset', name)
    else if (added) return null
    return { genre: 'classes', name: name ? `${domain} · ${name}` : domain, to: `/domaines/${domain}?${params.toString()}` }
  }
  return null
}

/** L'adresse de « Consulter » : l'écran, dans l'espace de la publication, sur le brouillon. */
function consultUrl(to: string, spaceId: string): string {
  const [path, query = ''] = to.split('?')
  const params = new URLSearchParams(query)
  params.set('espace', spaceId)
  params.set(DRAFT_CONTENT_PARAM, '1')
  return `${path}?${params.toString()}`
}

export function DraftDiagrams({
  spaceId,
  branchId,
  files,
}: {
  spaceId: string
  /** La branche de la page de publication ; absente, celle de l'en-tête est supposée. */
  branchId?: string
  files: readonly DraftObjectItem[]
}) {
  const { t } = useTranslation()
  const workspace = useOptionalWorkspace()
  const seen = new Map<string, DraftDiagram>()
  for (const f of files) {
    if (f.state === 'deleted') continue
    const diagram = diagramOf(f.path)
    if (diagram && !seen.has(diagram.to)) seen.set(diagram.to, diagram)
  }
  // L'onglet ouvert montre la branche regardée (en-tête) : une page de publication d'une autre
  // branche ne propose pas d'y ouvrir ce qui ne serait pas son brouillon.
  const otherBranch = Boolean(branchId && workspace?.branchId && workspace.branchId !== branchId)
  if (seen.size === 0 || otherBranch) return null
  return (
    <section className="stack stack-tight" aria-label={t('draftDiagramsTitle')}>
      <p className="panel-label">{t('draftDiagramsTitle')}</p>
      <ul className="list-plain stack stack-tight">
        {[...seen.values()].map((d) => (
          <li key={d.to} className="row">
            <span className="muted small">{t(`draftDiagramGenre_${d.genre}`)}</span>
            <code>{d.name}</code>
            <a
              className="btn btn-sm"
              href={consultUrl(d.to, spaceId)}
              target="_blank"
              rel="noopener noreferrer"
              aria-label={t('draftDiagramConsultLabel', { name: d.name })}
            >
              {t('draftDiagramConsult')}
            </a>
          </li>
        ))}
      </ul>
    </section>
  )
}
