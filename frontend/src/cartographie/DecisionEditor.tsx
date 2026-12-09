import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoDmnObject, DmnShapeStyle } from '../apiClient'
import { DiagramFrame } from '../components/DiagramFrame'
import { ErrorList } from '../components/ErrorList'
import type { DiagramNavigator, RelatedNames } from '../diagramNavigator'
import { Dialog } from './DialogParts'
import {
  DMN_CHANGE_EVENT,
  DMN_SELECTION_EVENT,
  DMN_TAG,
  DMN_VIEW_EVENT,
  dmnLinkedSearch,
  dmnNavigator,
  loadUrbanDmn,
  nodeStyleOf,
  referencedName,
  tableTarget,
} from './urbanDmn'
import type { DmnAttachContext, DmnDecisionEntry, DmnElement, DmnHostObject, DmnSelectedElement, DmnViewDetail } from './urbanDmn'

// L'éditeur d'une décision (ticket 370d1409) : l'élément `<urban-dmn>`, qui reçoit le
// XML tel quel et les objets référencés avec leur nom à jour (il les applique). Son thème
// suit celui d'Ossie par le raccord `--urban-dmn-*` de styles.css. Le composant montre
// soit le schéma, soit la table d'une décision (pas les deux côte à côte) : `view` passe
// de l'un à l'autre. Le composant prévient de chaque changement de vue, même venu d'un
// geste dans l'éditeur (« Retour au schéma », table ouverte depuis le schéma) : `onViewChange`
// garde le sélecteur de la page d'accord (ticket 4087580f). Sans le droit d'écrire, il
// s'ouvre en lecture seule (ticket 9bdd5298) : on navigue, on ouvre la
// table, rien ne se modifie. `attach` fournit la commande « Rattacher » du composant
// (ticket 1112c0c0) : sans lui, la commande n'existe pas. « Table » ouvre la table de la
// décision sélectionnée, ou demande laquelle — parmi celles sélectionnées, ou parmi toutes
// celles du modèle quand aucune ne l'est (tickets a82fa90f et f797b23c, voir `tableTarget`).
// Recherche (Ctrl/Commande + F) et recadrage : `DiagramFrame`, commun à tous les diagrammes ;
// inactifs tant que la table est affichée (le schéma est masqué). La recherche porte sur
// tous les éléments dessinés sur le schéma, rattachés ou non à un objet de la cartographie
// (urban-dmn 3.0.0). Elle est confiée à Ossie (délégué `search`) : un élément rattaché est
// aussi trouvé par le nom de son objet dans la cartographie (`dmnLinkedSearch`), même
// renommé, et par le nom des objets que la cartographie relie à cet objet (`related`).

export type DecisionView = 'schema' | 'table'

interface Props {
  xml: string
  references: CartoDmnObject[]
  view: DecisionView
  /** Lecture seule : posée avant l'ajout de l'élément à la page (lue à sa création). */
  readOnly?: boolean
  /** À chaque modification du modèle (indicateur « modifié »). */
  onChanged?: () => void
  /** À chaque changement de la vue affichée, quelle qu'en soit l'origine. */
  onViewChange?: (view: DecisionView) => void
  /** Le choix de l'objet d'un élément existant ; lu à la création de l'élément. */
  attach?: (context: DmnAttachContext) => Promise<DmnHostObject | null>
  /** Une fois la décision ouverte : l'élément, pour la pose et l'enregistrement. */
  onReady?: (element: DmnElement) => void
  /** Le nombre de décisions du modèle, à l'ouverture et après chaque modification ;
   * `null` s'il n'a pas pu être lu. */
  onDecisionCount?: (count: number | null) => void
  /** À chaque changement de la sélection du schéma (la grille de propriétés s'en nourrit). */
  onSelection?: (selection: DmnSelectedElement[]) => void
  /** Le style des formes par slug de type de l'espace (personnalisation, ticket 78636c31). */
  styles?: Record<string, DmnShapeStyle>
  /** De quoi lire les objets que la cartographie relie à ceux du diagramme : la recherche
   *  les trouve aussi par leur nom (`useRelatedNames`). Absent : pas de recherche par là. */
  related?: RelatedNames
}

/** Les décisions du modèle ; `null` quand `decisions()` lève (aucun modèle ouvert…) : on
 * retombe alors sur l'ouverture sans id, jamais sur une exception (ticket f797b23c). */
function readDecisions(element: DmnElement): DmnDecisionEntry[] | null {
  try {
    return element.decisions()
  } catch {
    return null
  }
}

function decisionCount(element: DmnElement): number | null {
  return readDecisions(element)?.length ?? null
}

/** La question « laquelle ? » : parmi les décisions sélectionnées, ou parmi toutes celles
 * du modèle quand aucune n'est sélectionnée. */
type Choosing = { among: 'selection' | 'model'; decisions: DmnDecisionEntry[] }

export function DecisionEditor({
  xml,
  references,
  view,
  readOnly = false,
  onChanged,
  onViewChange,
  attach,
  onReady,
  onDecisionCount,
  onSelection,
  styles,
  related,
}: Props) {
  const { t } = useTranslation()
  const host = useRef<HTMLDivElement | null>(null)
  const element = useRef<DmnElement | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [opened, setOpened] = useState(0)
  const [navigator, setNavigator] = useState<DiagramNavigator | null>(null)
  // La question « laquelle ? » (plusieurs décisions sélectionnées, ou aucune parmi plusieurs).
  const [choosing, setChoosing] = useState<Choosing | null>(null)
  // Les rappels changent à chaque rendu : on garde les derniers sans recréer l'élément.
  const latest = useRef({ references, onChanged, onViewChange, attach, onReady, onDecisionCount, onSelection, styles, related })
  latest.current = { references, onChanged, onViewChange, attach, onReady, onDecisionCount, onSelection, styles, related }

  useEffect(() => {
    let cancelled = false
    const container = host.current
    setError(null)
    loadUrbanDmn()
      .then(() => {
        if (cancelled || !container) return
        const created = document.createElement(DMN_TAG) as DmnElement
        created.readOnly = readOnly
        // Le nom, dans la cartographie, des objets rattachés depuis l'ouverture, par
        // `type/CLÉ` (ticket cfd71bdf : une clé n'est unique que dans son type).
        const attached = new Map<string, string>()
        const linked = dmnLinkedSearch(
          (ref) => referencedName(latest.current.references, ref) ?? attached.get(`${ref.type ?? ''}/${ref.cle}`),
          (objects) => latest.current.related?.(objects) ?? Promise.resolve({}),
        )
        created.delegates = {
          resolveObjectName: (ref) => referencedName(latest.current.references, ref),
          // Le style réglé pour le type de l'objet, à la création de l'élément (ticket 78636c31).
          resolveNodeStyle: (ref) => nodeStyleOf(latest.current.styles?.[ref.type ?? '']),
          ...(latest.current.attach
            ? {
                attach: async (context: DmnAttachContext) => {
                  const chosen = (await latest.current.attach?.(context)) ?? null
                  if (chosen) attached.set(`${chosen.type ?? ''}/${chosen.cle}`, chosen.nom)
                  return chosen
                },
              }
            : {}),
          search: linked.delegate,
        }
        created.addEventListener(DMN_CHANGE_EVENT, () => {
          latest.current.onChanged?.()
          latest.current.onDecisionCount?.(decisionCount(created))
        })
        created.addEventListener(DMN_SELECTION_EVENT, (event) => {
          const detail = (event as CustomEvent<{ selection?: DmnSelectedElement[] }>).detail
          latest.current.onSelection?.(detail?.selection ?? created.selection ?? [])
        })
        created.addEventListener(DMN_VIEW_EVENT, (event) => {
          const detail = (event as CustomEvent<DmnViewDetail>).detail
          if (detail?.vue === 'schema' || detail?.vue === 'table') latest.current.onViewChange?.(detail.vue)
        })
        container.replaceChildren(created)
        created.setXml(xml, { referencedObjects: references })
        if (created.lastError) {
          setError(created.lastError)
          return
        }
        applyPatterns(created, latest.current.styles)
        element.current = created
        setOpened((n) => n + 1)
        setNavigator(dmnNavigator(created, linked))
        latest.current.onDecisionCount?.(decisionCount(created))
        latest.current.onReady?.(created)
      })
      .catch((e: unknown) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e))
      })
    return () => {
      cancelled = true
      element.current = null
      setNavigator(null)
      container?.replaceChildren()
    }
  }, [xml, references, readOnly])

  // Une erreur du composant laisse le schéma affiché, et le sélecteur revient sur
  // « Schéma » pour rester d'accord avec lui (critère 8).
  const failed = useRef((message: string) => {
    setError(message)
    latest.current.onViewChange?.('schema')
  })

  // N'agit que si la vue demandée n'est pas déjà celle affichée : une table ouverte par un
  // geste dans l'éditeur remonte par `onViewChange`, sans rouvrir la première décision.
  useEffect(() => {
    const current = element.current
    if (!current || opened === 0) return
    if (view === 'table' && current.openedDecisionId === undefined) {
      const target = tableTarget(current.selection ?? [], readDecisions(current))
      if (target.kind === 'open') {
        openTable(current, target.decisionId, failed.current)
        return
      }
      // Tant qu'aucune table n'est ouverte, le sélecteur dit « Schéma » : c'est ce qui est
      // affiché. L'ouverture choisie le fera passer sur « Table » par `urban-dmn-view`.
      latest.current.onViewChange?.('schema')
      if (target.kind === 'choose') setChoosing({ among: target.among, decisions: target.decisions })
    } else if (view === 'schema' && current.openedDecisionId !== undefined) {
      current.closeDecisionTable()
    }
  }, [view, opened])

  return (
    <>
      <ErrorList messages={error ? [t('cartoDecisionEditorError', { message: error })] : []} />
      <DiagramFrame
        className="carto-decision-editor"
        label={t('cartoDecisionEditor')}
        hostRef={host}
        navigator={navigator}
        active={view === 'schema'}
      />
      {choosing ? (
        <DecisionChoice
          among={choosing.among}
          decisions={choosing.decisions}
          onChoose={(decisionId) => {
            setChoosing(null)
            if (element.current) openTable(element.current, decisionId, failed.current)
          }}
          onCancel={() => setChoosing(null)}
        />
      ) : null}
    </>
  )
}

/** Réapplique le motif de trait réglé par type aux éléments rattachés : il n'est pas écrit
 * dans le fichier DMN (présentation seulement, contrat d'urban-dmn), seules les couleurs y
 * voyagent. N'appelle que le motif, sans couleur : rien ne change dans le modèle, donc pas de
 * « modifié » à l'ouverture. En lecture seule aussi : depuis urban-dmn 3.0.1, le composant y
 * accepte un style fait du seul motif (il refusait tout `setNodeStyle` en 3.0.0, défaut
 * signalé). Un élément sans forme est ignoré. */
function applyPatterns(element: DmnElement, styles: Record<string, DmnShapeStyle> | undefined) {
  if (!styles) return
  for (const ref of element.references()) {
    const motif = styles[ref.type ?? '']?.motif
    if (!motif) continue
    try {
      element.setNodeStyle(ref.elementId, { traitStyle: motif })
    } catch {
      // Élément rattaché sans forme dessinée : pas de trait à styler.
    }
  }
}

function openTable(element: DmnElement, decisionId: string | undefined, fail: (message: string) => void) {
  element.openDecisionTable(decisionId).catch((e: unknown) => fail(e instanceof Error ? e.message : String(e)))
}

/** « Quelle décision ? » : les décisions proposées, par nom ; l'id en second libellé
 * distingue deux décisions de même nom. Une décision sans table est proposée quand même
 * (le composant offre d'en créer une), avec un repère. Annuler laisse le schéma. */
function DecisionChoice({
  among,
  decisions,
  onChoose,
  onCancel,
}: {
  among: 'selection' | 'model'
  decisions: DmnDecisionEntry[]
  onChoose: (decisionId: string) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  return (
    <Dialog title={t('cartoDmnTableChoose')} onClose={onCancel}>
      <p className="muted">{t(among === 'model' ? 'cartoDmnTableChooseHintModel' : 'cartoDmnTableChooseHint')}</p>
      <ul className="carto-dmn-tools">
        {decisions.map((d) => (
          <li key={d.elementId}>
            <button type="button" className="carto-dmn-tool" onClick={() => onChoose(d.elementId)}>
              <span className="carto-dmn-tool-text">
                <span className="carto-dmn-tool-name">{d.nom || d.elementId}</span>
                <span className="carto-dmn-tool-element mono">{d.elementId}</span>
                {d.aTable ? null : <span className="muted small">{t('cartoDmnTableNone')}</span>}
              </span>
            </button>
          </li>
        ))}
      </ul>
      <div className="row">
        <button type="button" className="btn" onClick={onCancel}>
          {t('cancel')}
        </button>
      </div>
    </Dialog>
  )
}
