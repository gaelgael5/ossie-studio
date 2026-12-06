import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { CartoDmnObject } from '../apiClient'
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
  tableTarget,
} from './urbanDmn'
import type { DmnAttachContext, DmnElement, DmnHostObject, DmnSelectedElement, DmnViewDetail } from './urbanDmn'

// L'éditeur d'une décision (ticket 370d1409) : l'élément `<urban-dmn>`, qui reçoit le
// XML tel quel et les objets référencés avec leur nom à jour (il les applique). Son thème
// suit celui d'Ossie par le raccord `--urban-dmn-*` de styles.css. Le composant montre
// soit le schéma, soit la table d'une décision (pas les deux côte à côte) : `view` passe
// de l'un à l'autre. Le composant prévient de chaque changement de vue, même venu d'un
// geste dans l'éditeur (« Back to Diagram », table ouverte depuis le schéma) : `onViewChange`
// garde le sélecteur de la page d'accord (ticket 4087580f). Sans le droit d'écrire, il
// s'ouvre en lecture seule (urban-dmn 0.1.1, ticket 9bdd5298) : on navigue, on ouvre la
// table, rien ne se modifie. `attach` fournit la commande « Rattacher » du composant
// (ticket 1112c0c0) : sans lui, la commande n'existe pas. « Table » ouvre la table de la
// décision sélectionnée, ou demande laquelle (ticket a82fa90f, voir `tableTarget`).
// Recherche (Ctrl/Commande + F) et recadrage : `DiagramFrame`, commun à tous les diagrammes ;
// inactifs tant que la table est affichée (le schéma est masqué). Depuis urban-dmn 2.0.0, la
// recherche porte sur les objets de la cartographie posés sur le schéma : un élément qui
// n'est rattaché à aucun objet n'est pas proposé (la fenêtre le dit quand il n'y en a
// aucun). Elle est confiée à Ossie (délégué `search`) : un élément rattaché est aussi trouvé
// par le nom de son objet dans la cartographie (`dmnLinkedSearch`), même renommé, et par le
// nom des objets que la cartographie relie à cet objet (`related`).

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
  /** « Table » demandée sans décision désignable : il faut en sélectionner une (`true`) ;
   * `false` dès que la sélection change ou qu'une table s'ouvre. */
  onSelectNeeded?: (needed: boolean) => void
  /** De quoi lire les objets que la cartographie relie à ceux du diagramme : la recherche
   *  les trouve aussi par leur nom (`useRelatedNames`). Absent : pas de recherche par là. */
  related?: RelatedNames
}

/** Le nombre de décisions ; `getSummary` lève une erreur sans modèle ouvert. */
function decisionCount(element: DmnElement): number | null {
  try {
    return element.getSummary().decisions
  } catch {
    return null
  }
}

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
  onSelectNeeded,
  related,
}: Props) {
  const { t } = useTranslation()
  const host = useRef<HTMLDivElement | null>(null)
  const element = useRef<DmnElement | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [opened, setOpened] = useState(0)
  const [navigator, setNavigator] = useState<DiagramNavigator | null>(null)
  // Plusieurs décisions sélectionnées : la question « laquelle ? » (critère 5).
  const [choosing, setChoosing] = useState<DmnSelectedElement[] | null>(null)
  // Les rappels changent à chaque rendu : on garde les derniers sans recréer l'élément.
  const latest = useRef({ references, onChanged, onViewChange, attach, onReady, onDecisionCount, onSelectNeeded, related })
  latest.current = { references, onChanged, onViewChange, attach, onReady, onDecisionCount, onSelectNeeded, related }

  useEffect(() => {
    let cancelled = false
    const container = host.current
    setError(null)
    loadUrbanDmn()
      .then(() => {
        if (cancelled || !container) return
        const created = document.createElement(DMN_TAG) as DmnElement
        created.readOnly = readOnly
        // Le nom, dans la cartographie, des objets rattachés depuis l'ouverture.
        const attached = new Map<string, string>()
        const linked = dmnLinkedSearch(
          (cle) => latest.current.references.find((r) => r.cle === cle)?.nom ?? attached.get(cle),
          (objects) => latest.current.related?.(objects) ?? Promise.resolve({}),
        )
        created.delegates = {
          resolveObjectName: (ref) => latest.current.references.find((r) => r.cle === ref.cle)?.nom,
          ...(latest.current.attach
            ? {
                attach: async (context: DmnAttachContext) => {
                  const chosen = (await latest.current.attach?.(context)) ?? null
                  if (chosen) attached.set(chosen.cle, chosen.nom)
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
        created.addEventListener(DMN_VIEW_EVENT, (event) => {
          const detail = (event as CustomEvent<DmnViewDetail>).detail
          if (detail?.vue === 'table') latest.current.onSelectNeeded?.(false)
          if (detail?.vue === 'schema' || detail?.vue === 'table') latest.current.onViewChange?.(detail.vue)
        })
        created.addEventListener(DMN_SELECTION_EVENT, () => latest.current.onSelectNeeded?.(false))
        container.replaceChildren(created)
        created.setXml(xml, { referencedObjects: references })
        if (created.lastError) {
          setError(created.lastError)
          return
        }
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
      const target = tableTarget(current.selection ?? [], decisionCount(current))
      if (target.kind === 'open') {
        openTable(current, target.decisionId, failed.current)
        return
      }
      // Tant qu'aucune table n'est ouverte, le sélecteur dit « Schéma » : c'est ce qui est
      // affiché. L'ouverture choisie le fera passer sur « Table » par `urban-dmn-view`.
      latest.current.onViewChange?.('schema')
      if (target.kind === 'choose') setChoosing(target.decisions)
      else if (target.kind === 'select') latest.current.onSelectNeeded?.(true)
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
        nothingNote={t('cartoDmnSearchNothing')}
      />
      {choosing ? (
        <DecisionChoice
          decisions={choosing}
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

function openTable(element: DmnElement, decisionId: string | undefined, fail: (message: string) => void) {
  element.openDecisionTable(decisionId).catch((e: unknown) => fail(e instanceof Error ? e.message : String(e)))
}

/** « Quelle décision ? » : les décisions sélectionnées, par nom ; l'id en second libellé
 * distingue deux décisions de même nom (critère 7). Annuler laisse le schéma. */
function DecisionChoice({
  decisions,
  onChoose,
  onCancel,
}: {
  decisions: DmnSelectedElement[]
  onChoose: (decisionId: string) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  return (
    <Dialog title={t('cartoDmnTableChoose')} onClose={onCancel}>
      <p className="muted">{t('cartoDmnTableChooseHint')}</p>
      <ul className="carto-dmn-tools">
        {decisions.map((d) => (
          <li key={d.elementId}>
            <button type="button" className="carto-dmn-tool" onClick={() => onChoose(d.elementId)}>
              <span className="carto-dmn-tool-text">
                <span className="carto-dmn-tool-name">{d.nom || d.elementId}</span>
                <span className="carto-dmn-tool-element mono">{d.elementId}</span>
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
