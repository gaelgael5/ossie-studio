import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { DiagramFrame } from '../components/DiagramFrame'
import { ErrorList } from '../components/ErrorList'
import type { DiagramNavigator, RelatedNames } from '../diagramNavigator'
import { ARCHIMATE_TAG, archimateLinkedSearch, archimateNavigator, loadUrbanArchimate } from './urbanArchimate'
import type { ArchimateDelegates, ArchimateElement } from './urbanArchimate'
import type { DiagramSelection } from './ModelInspector'

// Le diagramme d'un modèle (ticket f5421cc7) : l'élément `<urban-archimate>`, qui reçoit
// le modèle hydraté par Ossie et ses délégués (boîte à outils, pose, relations
// permises). Son thème suit celui d'Ossie par le raccord `urban-archimate { --ua-* }`
// de styles.css. En lecture seule, ni boîte à outils ni modification.
// Ticket 5468fbed : le panneau de propriétés du composant est masqué (`no-properties`) ;
// la sélection remonte à l'inspecteur d'Ossie.
// Bug 6b5aa6d4 : un modèle rechargé (après « Enregistrer ») recrée l'élément ; l'ancien,
// retiré du document, ne répond plus (« composant non attaché au document »). `onDetached`
// le signale dès son retrait, sans attendre l'`onReady` du suivant.
// Recherche d'un objet (Ctrl/Commande + F) et recadrage : `DiagramFrame`, commun à tous les
// diagrammes ; un objet posé dans une autre vue du modèle y est trouvé, sa vue s'ouvre. La
// recherche est confiée à Ossie (délégué `search`, urban-archimate 0.6.0) : un objet est
// aussi trouvé par son nom dans la cartographie (`archimateLinkedSearch`), et par le nom des
// objets que la cartographie lui relie, même absents du modèle (`related`). Une relation
// sans nom s'y lit « source → cible ».

interface Props {
  hydrated: Record<string, unknown>
  delegates: ArchimateDelegates
  readOnly: boolean
  /** À chaque modification du dessin (indicateur « modifié »). */
  onChanged?: () => void
  /** Une fois le modèle chargé : l'élément, pour l'enregistrement (ticket c3dd045c). */
  onReady?: (element: ArchimateElement) => void
  /** L'élément retiré du document (modèle rechargé, page quittée) : ne plus l'appeler.
   *  Le suivant arrive par `onReady`, une fois son modèle chargé (bug 6b5aa6d4). */
  onDetached?: () => void
  /** L'élément ou la relation sélectionné (vide : rien de sélectionné). */
  onSelection?: (selection: DiagramSelection) => void
  /** De quoi lire les objets que la cartographie relie à ceux du diagramme : la recherche
   *  les trouve aussi par leur nom (`useRelatedNames`). Absent : pas de recherche par là. */
  related?: RelatedNames
  /** Enregistrement en cours ou modèle en relecture : le dessin est inerte et le dit. */
  frozen?: boolean
}

export function ModelDiagram({
  hydrated,
  delegates,
  readOnly,
  onChanged,
  onReady,
  onDetached,
  onSelection,
  related,
  frozen = false,
}: Props) {
  const { t } = useTranslation()
  const host = useRef<HTMLDivElement | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [navigator, setNavigator] = useState<DiagramNavigator | null>(null)
  // Les rappels changent à chaque rendu : on garde les derniers sans recréer l'élément.
  const latest = useRef({ delegates, onChanged, onReady, onDetached, onSelection, related })
  latest.current = { delegates, onChanged, onReady, onDetached, onSelection, related }
  // Décision de Gael, ticket 8ec42b4f : dessin inerte pendant l'enregistrement et la relecture
  // (la page dit quand, `frozen`). Un modèle relu qui ne s'ouvre pas montre son erreur au
  // lieu de laisser croire à un enregistrement sans fin.
  const inert = frozen && error === null

  // `inert` sur la zone de l'élément : ni souris ni clavier n'y entrent (le composant est
  // dans une racine d'ombre, on ne peut pas le désactiver de l'intérieur). La barre du cadre
  // (rechercher, recentrer) reste utilisable : elle ne modifie pas le dessin.
  useEffect(() => {
    host.current?.toggleAttribute('inert', inert)
    host.current?.classList.toggle('diagram-frame-host-frozen', inert)
  }, [inert])

  useEffect(() => {
    let cancelled = false
    const container = host.current
    setError(null)
    loadUrbanArchimate()
      .then(async () => {
        if (cancelled || !container) return
        const element = document.createElement(ARCHIMATE_TAG) as ArchimateElement
        // Avant l'ajout au document : le mode est lu à la création de l'éditeur.
        element.readOnly = readOnly
        element.noProperties = true
        // Gael : « dans la boîte à outils les catégories toujours collapsées ; si j'en ouvre
        // une la précédente se collapse » (ticket 8a216933, urban-archimate 0.2.2).
        element.toolboxAccordeon = true
        const linked = archimateLinkedSearch((objects) => latest.current.related?.(objects) ?? Promise.resolve({}))
        element.delegates = {
          toolbox: (context) => latest.current.delegates.toolbox?.(context) ?? Promise.resolve([]),
          drop: (cle) => latest.current.delegates.drop!(cle),
          allowedRelations: (source, target) =>
            latest.current.delegates.allowedRelations?.(source, target) ?? Promise.resolve([]),
          // Le geste « relier » confié à Ossie (urban-archimate 0.2.0, ticket b7e31e48).
          ...(latest.current.delegates.connect
            ? { connect: (source: string, target: string) => latest.current.delegates.connect!(source, target) }
            : {}),
          search: linked.delegate,
        }
        element.addEventListener('changed', () => latest.current.onChanged?.())
        element.addEventListener('selection', (event) =>
          latest.current.onSelection?.(((event as CustomEvent).detail ?? {}) as DiagramSelection),
        )
        container.replaceChildren(element)
        await element.loadModel(hydrated)
        if (cancelled) return
        setNavigator(archimateNavigator(element, linked))
        latest.current.onReady?.(element)
      })
      .catch((e: unknown) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e))
      })
    return () => {
      cancelled = true
      setNavigator(null)
      container?.replaceChildren()
      latest.current.onDetached?.()
    }
  }, [hydrated, readOnly])

  return (
    <>
      <ErrorList messages={error ? [t('cartoDiagramError', { message: error })] : []} />
      {/* La lecture seule se voit : sinon un geste sans effet passerait pour une panne. */}
      {inert ? (
        <p className="carto-model-frozen" role="status">
          {t('cartoModelFrozen')}
        </p>
      ) : null}
      <DiagramFrame className="carto-model-canvas" label={t('cartoDiagram')} hostRef={host} navigator={navigator} />
    </>
  )
}
