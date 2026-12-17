import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { DiagramFrame } from '../components/DiagramFrame'
import { ErrorList } from '../components/ErrorList'
import type { DiagramNavigator, RelatedNames } from '../diagramNavigator'
import { ARCHIMATE_TAG, archimateLinkedSearch, archimateNavigator, loadUrbanArchimate } from './urbanArchimate'
import type {
  ArchimateDelegates,
  ArchimateElement,
  ArchimateGeneric,
  ArchimateLegendChange,
  ArchimateLinkEnd,
  ToolboxContext,
} from './urbanArchimate'
import type { DiagramSelection } from './ModelInspector'
import { NO_RELATION_STYLES, applyRelationStyles } from './relationStyles'
import type { RelationStyles } from './relationStyles'
import { nextFrames } from './svgExport'

// Le diagramme d'un modèle (ticket f5421cc7) : l'élément `<urban-archimate>`, qui reçoit
// le modèle hydraté par Ossie et ses délégués (boîte à outils, pose, relations
// permises). Son thème suit celui d'Ossie par le raccord `urban-archimate { --ua-* }`
// de styles.css. En lecture seule, ni boîte à outils ni modification.
// Ticket 5468fbed : le panneau de propriétés du composant est masqué (`no-properties`) ;
// la sélection remonte à l'inspecteur d'Ossie.
// Un modèle relu (après « Enregistrer », ou relecture du compagnon) est rechargé DANS le même
// élément, sur la vue affichée (`loadModel(…, { vue })`, urban-archimate 0.10.0) : la vue, le
// zoom et la position restent tels quels. Gael (12/12/2026) : « il faut vraiment que pendant
// l'enregistrement rien ne bouge ». Écarté : recréer l'élément à chaque relecture (ce qui se
// faisait) ; le nouveau s'ouvrait sur la première vue, revenait sur la bonne au bout de
// quelques secondes, et le zoom et la position étaient perdus. L'élément n'est recréé que si
// le mode lecture seule change, ou à l'arrivée sur la page. `onDetached` signale son retrait
// (page quittée, bug 6b5aa6d4).
// Recherche d'un objet (Ctrl/Commande + F) et recadrage : `DiagramFrame`, commun à tous les
// diagrammes ; un objet posé dans une autre vue du modèle y est trouvé, sa vue s'ouvre. La
// recherche est confiée à Ossie (délégué `search`, urban-archimate 0.6.0) : un objet est
// aussi trouvé par son nom dans la cartographie (`archimateLinkedSearch`), et par le nom des
// objets que la cartographie lui relie, même absents du modèle (`related`). Une relation
// sans nom s'y lit « source → cible ».
// Hors de l'éditeur d'un modèle, pas de marque « non traduit » (`noUntranslatedMark`, ticket
// 378c7cfb, urban-archimate 0.15.0) : décision de Gael (15/12/2026), le lecteur voit le nom
// d'origine d'un objet non traduit, sans italique ni cercle ; l'éditeur la garde, même en
// lecture seule, parce que c'est là qu'on traduit.
// Les disparus et les relations incohérentes sont désignés au composant
// (`setObjectsInError`, ticket 838c15e1) : leur nom « ⚠ … » est dessiné en rouge, sinon il se
// perd parmi les autres étiquettes. La liste se pose à la création de l'élément, puis à
// chaque changement seulement (après le retrait des disparus : vide).
// Le style du trait des relations par type (`setRelationStyles`, ticket 1b3f33e3) suit la même
// règle : donné avant le premier chargement, redonné quand la table change (liste des types
// relue). Le composant le garde d'un chargement à l'autre et ne l'enregistre jamais.
// La légende du modèle (ticket 87a8eec1, urban-archimate 0.17.0) remonte par `legend-change`
// (au chargement, au changement de vue, à chaque item, marquage ou cartouche, annulation
// comprise) : la page en tire le bouton « Légende », qu'elle pose dans la barre du cadre (`tools`).

interface Props {
  hydrated: Record<string, unknown>
  delegates: ArchimateDelegates
  readOnly: boolean
  /** À chaque modification du dessin (indicateur « modifié »). */
  onChanged?: () => void
  /** Une fois le modèle chargé : l'élément, pour l'enregistrement (ticket c3dd045c). Au premier
   *  chargement d'un élément, la page peut rendre une promesse (ouverture d'une vue, objet
   *  demandé montré) : le dessin est centré une fois elle réglée, sauf si elle rend `false`
   *  (un objet demandé est à l'écran, le recentrer l'en ferait sortir). */
  onReady?: (element: ArchimateElement) => void | boolean | Promise<void | boolean>
  /** L'élément retiré du document (modèle rechargé, page quittée) : ne plus l'appeler.
   *  Le suivant arrive par `onReady`, une fois son modèle chargé (bug 6b5aa6d4). */
  onDetached?: () => void
  /** L'élément ou la relation sélectionné (vide : rien de sélectionné). */
  onSelection?: (selection: DiagramSelection) => void
  /** Une copie gardée pour un collage (Ctrl + C, clic droit), ticket 5c7290d2. */
  onCopy?: () => void
  /** De quoi lire les objets que la cartographie relie à ceux du diagramme : la recherche
   *  les trouve aussi par leur nom (`useRelatedNames`). Absent : pas de recherche par là. */
  related?: RelatedNames
  /** Enregistrement en cours ou modèle en relecture : le dessin est inerte et le dit. */
  frozen?: boolean
  /** Les cultures du modèle ou la culture affichée ont changé, au chargement compris
   *  (`culture-change`, urban-archimate 0.13.0, ticket cde9907e). */
  onCultureChange?: (change: ModelCultureChange) => void
  /** Sans la marque « non traduit » : un lecteur hors de l'éditeur (ticket 378c7cfb). */
  noUntranslatedMark?: boolean
  /** Les clés des disparus et des relations incohérentes, dessinés en rouge (ticket
   *  838c15e1) ; vide : aucun. */
  objectsInError?: readonly string[]
  /** Le style du trait des relations, par slug de type (ticket 1b3f33e3) ; vide : la notation. */
  relationStyles?: RelationStyles
  /** La légende ou le cartouche de la vue affichée ont changé, au chargement compris
   *  (`legend-change`, urban-archimate 0.17.0, ticket 87a8eec1). */
  onLegendChange?: (change: ArchimateLegendChange) => void
  /** Les outils propres à l'écran, dans la barre du cadre (le bouton « Légende »). */
  tools?: ReactNode
}

const NO_KEYS: readonly string[] = []

/** Le détail de `culture-change`. */
export interface ModelCultureChange {
  cultures: string[]
  culture_affichee: string | null
}

export function ModelDiagram({
  hydrated,
  delegates,
  readOnly,
  onChanged,
  onReady,
  onDetached,
  onSelection,
  onCopy,
  related,
  frozen = false,
  onCultureChange,
  noUntranslatedMark = false,
  objectsInError = NO_KEYS,
  relationStyles = NO_RELATION_STYLES,
  onLegendChange,
  tools,
}: Props) {
  const { t } = useTranslation()
  const host = useRef<HTMLDivElement | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [navigator, setNavigator] = useState<DiagramNavigator | null>(null)
  // Les rappels changent à chaque rendu : on garde les derniers sans recréer l'élément.
  const latest = useRef({ delegates, onChanged, onReady, onDetached, onSelection, onCopy, related, onCultureChange, onLegendChange })
  latest.current = { delegates, onChanged, onReady, onDetached, onSelection, onCopy, related, onCultureChange, onLegendChange }
  // Le modèle à montrer, l'élément en place et le modèle qu'il a chargé : un modèle relu se
  // recharge dans cet élément (`sync`), sans le recréer.
  const wanted = useRef(hydrated)
  wanted.current = hydrated
  const mounted = useRef<ArchimateElement | null>(null)
  const loaded = useRef<Record<string, unknown> | null>(null)
  const loading = useRef(false)
  // La liste d'erreurs voulue et celle déjà donnée à l'élément en place : un rendu qui ne la
  // change pas n'appelle pas le composant.
  const errorKeys = useRef(objectsInError)
  errorKeys.current = objectsInError
  const errorsApplied = useRef<string | null>(null)
  // Même chose pour la table des styles : comparée par son contenu, la liste des types relue
  // rend un nouvel objet à chaque fois.
  const styles = useRef(relationStyles)
  styles.current = relationStyles
  const stylesApplied = useRef<string | null>(null)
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
    // Les vues déjà cadrées (ou montrées sur un objet) de cet élément : le composant ne cadre
    // pas une vue qu'on ouvre, on le fait à sa première visite seulement, pour ne pas faire
    // perdre à la personne le zoom qu'elle a laissé sur une vue qu'elle retrouve.
    const fitted = new Set<string>()
    // Compte les sélections reçues : une vue ouverte par `select` (recherche, objet demandé)
    // émet la sienne juste après `vue-changed`, et l'objet cherché doit rester à l'écran. Le
    // composant ne dit pas d'où vient un changement de vue.
    let selections = 0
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
        element.noUntranslatedMark = noUntranslatedMark
        // Avant le chargement, permis par le composant : le premier dessin est déjà en rouge.
        // Aucun appel sans disparu : la liste du composant est vide à sa création.
        const initialErrors = [...errorKeys.current]
        if (initialErrors.length > 0) element.setObjectsInError?.(initialErrors)
        errorsApplied.current = initialErrors.join('\n')
        // Les styles aussi, avant le chargement : le premier dessin a déjà le bon trait.
        applyRelationStyles(element, styles.current)
        stylesApplied.current = JSON.stringify(styles.current)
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
          // Le « + » des onglets confié à Ossie (urban-archimate 0.12.0) : sa fenêtre, sa liste
          // de points de vue. Absent, le composant garde son formulaire.
          ...(latest.current.delegates.addView
            ? { addView: (context: Parameters<NonNullable<ArchimateDelegates['addView']>>[0]) => latest.current.delegates.addView!(context) }
            : {}),
          search: linked.delegate,
          // Le collage confié à Ossie (urban-archimate 0.12.0, ticket 5c7290d2).
          ...(latest.current.delegates.paste
            ? { paste: (keys: string[], context: ToolboxContext) => latest.current.delegates.paste!(keys, context) }
            : {}),
          // La maquette (urban-archimate 0.12.0, ticket 4a43e2d2) : les liens dessinés permis
          // et « Rattacher à un objet », confiés à Ossie.
          ...(latest.current.delegates.allowedGenericRelations
            ? {
                allowedGenericRelations: (source: ArchimateLinkEnd, cible: ArchimateLinkEnd) =>
                  latest.current.delegates.allowedGenericRelations!(source, cible),
              }
            : {}),
          ...(latest.current.delegates.attach
            ? {
                attach: (generique: ArchimateGeneric, context: ToolboxContext) =>
                  latest.current.delegates.attach!(generique, context),
              }
            : {}),
        }
        element.addEventListener('changed', () => latest.current.onChanged?.())
        element.addEventListener('copy', () => latest.current.onCopy?.())
        element.addEventListener('culture-change', (event) =>
          latest.current.onCultureChange?.(((event as CustomEvent).detail ?? { cultures: [], culture_affichee: null }) as ModelCultureChange),
        )
        element.addEventListener('selection', (event) =>
          latest.current.onSelection?.(((event as CustomEvent).detail ?? {}) as DiagramSelection),
        )
        element.addEventListener('legend-change', (event) =>
          latest.current.onLegendChange?.(((event as CustomEvent).detail ?? { items: [], affichee: false }) as ArchimateLegendChange),
        )
        container.replaceChildren(element)
        const first = wanted.current
        loading.current = true
        await element.loadModel(first)
        loading.current = false
        if (cancelled) return
        mounted.current = element
        loaded.current = first
        // Une liste changée pendant ce premier chargement : donnée maintenant.
        applyErrors()
        applyStyles()
        // Le centrage ne se fait qu'à l'arrivée (élément créé), jamais au rechargement d'un modèle
        // relu (`sync`) : là, la personne garde son zoom et sa position (Gael, 12/12/2026 :
        // « quand j'ouvre un modèle archimate, le modèle devrait être au milieu de l'écran »).
        // `fit` ne cadre que ce qui est dessiné : on attend donc que la page ait ouvert la vue
        // voulue et montré l'objet demandé, puis le dessin (deux images, comme `svgExport`).
        // Un cadre masqué n'est pas un cas à boucler : le composant garde la demande et la
        // joue quand l'élément prend une taille (`_pendingFit`, 0.16.0).
        element.addEventListener('selection', () => {
          selections += 1
        })
        element.addEventListener('vue-changed', (event) => {
          const id = (event as CustomEvent<{ vueId?: string }>).detail?.vueId
          if (!id || fitted.has(id)) return
          fitted.add(id)
          // Une vue ouverte par `select` est déjà cadrée sur l'objet cherché, et la vue
          // d'ouverture l'est par le centrage d'arrivée plus bas.
          if (arriving) return
          const before = selections
          void nextFrames().then(() => {
            if (mounted.current === element && selections === before) element.fit?.()
          })
        })
        setNavigator(archimateNavigator(element, linked))
        let arriving = true
        let settled: void | boolean = undefined
        try {
          settled = await latest.current.onReady?.(element)
        } catch {
          // La page n'a pas pu ouvrir la vue ou l'objet voulu : le dessin est centré quand même.
        }
        if (cancelled) return
        await nextFrames()
        if (!cancelled && settled !== false) element.fit?.()
        const shown = element.editor?.currentVue?.id
        if (shown) fitted.add(shown)
        arriving = false
        // Un modèle relu pendant ce premier chargement : rechargé tout de suite.
        await sync()
      })
      .catch((e: unknown) => {
        loading.current = false
        if (!cancelled) setError(e instanceof Error ? e.message : String(e))
      })
    return () => {
      cancelled = true
      mounted.current = null
      loaded.current = null
      setNavigator(null)
      container?.replaceChildren()
      latest.current.onDetached?.()
    }
    // `hydrated` n'en est volontairement pas : un modèle relu passe par `sync`, sans recréer.
    // `noUntranslatedMark` est fixé par l'écran (lecteur ou éditeur), il ne change pas.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [readOnly])

  // La liste d'erreurs changée (disparus retirés, modèle relu) : redonnée à l'élément en place.
  const applyErrors = (): void => {
    const element = mounted.current
    const key = errorKeys.current.join('\n')
    if (!element || errorsApplied.current === key) return
    element.setObjectsInError?.([...errorKeys.current])
    errorsApplied.current = key
  }
  const applyStyles = (): void => {
    const element = mounted.current
    const key = JSON.stringify(styles.current)
    if (!element || stylesApplied.current === key) return
    applyRelationStyles(element, styles.current)
    stylesApplied.current = key
  }
  const stylesKey = JSON.stringify(relationStyles)
  useEffect(() => {
    applyStyles()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stylesKey])
  const errorsKey = objectsInError.join('\n')
  useEffect(() => {
    applyErrors()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [errorsKey])

  // Recharge le dernier modèle voulu dans l'élément en place, sur la vue qu'il affiche. Un
  // seul chargement à la fois ; un modèle arrivé entre-temps est chargé à la suite.
  const sync = async (): Promise<void> => {
    const element = mounted.current
    if (!element || loading.current) return
    while (mounted.current === element && wanted.current !== loaded.current) {
      const next = wanted.current
      const vue = element.editor?.currentVue?.id
      loading.current = true
      try {
        setError(null)
        await element.loadModel(next, vue ? { vue } : undefined)
        loaded.current = next
      } catch (e: unknown) {
        // Repli : le modèle relu ne s'ouvre pas ; l'erreur est montrée, l'ancien dessin reste.
        loaded.current = next
        setError(e instanceof Error ? e.message : String(e))
        return
      } finally {
        loading.current = false
      }
      if (mounted.current !== element) return
      latest.current.onReady?.(element)
    }
  }

  useEffect(() => {
    void sync()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hydrated])

  return (
    <>
      <ErrorList messages={error ? [t('cartoDiagramError', { message: error })] : []} />
      {/* La lecture seule se voit : sinon un geste sans effet passerait pour une panne. */}
      {inert ? (
        <p className="carto-model-frozen" role="status">
          {t('cartoModelFrozen')}
        </p>
      ) : null}
      <DiagramFrame className="carto-model-canvas" label={t('cartoDiagram')} hostRef={host} navigator={navigator} tools={tools} />
    </>
  )
}
