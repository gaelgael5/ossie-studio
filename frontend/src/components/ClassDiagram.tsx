import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { DiagramFrame } from './DiagramFrame'
import { ErrorList } from './ErrorList'
import type { DiagramNavigator } from '../diagramNavigator'
import {
  CLASS_CHANGE_EVENT,
  CLASS_CONNECT_EVENT,
  CLASS_ERROR_EVENT,
  CLASS_REFERENCE_UNRESOLVED,
  CLASS_REQUEST_EVENT,
  CLASS_SELECT_EVENT,
  CLASS_TAG,
  classLinkedSearch,
  classNavigator,
  loadUrbanClass,
} from '../urbanClass'
import type {
  ClassConnectDetail,
  ClassErrorDetail,
  ClassExtend,
  ClassItem,
  ClassRequestDetail,
  ClassSchemaResolver,
  ClassSelectDetail,
  UrbanClassElement,
} from '../urbanClass'

// Un diagramme de classes ou entité-relation dessiné par `<urban-class>` (epic docflow
// dfd37035) : l'élément reçoit le texte Mermaid et son annexe (`setSource`). C'est le seul
// endroit où Ossie crée l'élément : le diagramme d'un domaine, celui d'un objet raw et les
// diagrammes collectés passent tous par ici.
//
// - Boîtes « par référence » (ticket 5d908702) : le délégué `schemaResolver` est posé une
//   fois, ici. Les pages n'ont pas de code de chargement de contenu : elles donnent
//   seulement de quoi résoudre une référence (`resolver`). Une référence qui ne se résout
//   pas (`REFERENCE_UNRESOLVED`) est dite au-dessus du dessin, le reste du diagramme intact.
// - Sélection : quand la page l'écoute (`onSelect`), elle est interceptée
//   (`preventDefault()` sur `urban-class-select`) et remontée à la page, qui affiche ses
//   propres propriétés ; sinon le composant garde sa sélection à lui.
// - Lecture seule (`readonly`) : on sélectionne, rien ne se modifie.
// - Hors lecture seule, seules les boîtes se déplacent (ticket 2edcc93e) : l'élément est
//   toujours en `structure="host"` (urban-class 1.1.0) et sans boîte à outils. Le diagramme
//   est une vue : toute demande de changer la structure (`urban-class-request` : retirer,
//   renommer, modifier un attribut…) est refusée — `apply()` n'est jamais appelé — et une
//   note le dit. Un déplacement (glisser, flèches, annuler) est remonté par `onChange` ; la
//   page décide d'en ranger les places. Le composant sélectionne la boîte qu'on vient de
//   glisser, dans la même tâche que le changement : cette sélection-là est marquée
//   (`afterMove`), pour qu'une page qui ouvre l'objet au clic ne le fasse pas après un
//   glisser.
// - Une page qui tient elle-même une partie de la structure (ticket 9493835b : les
//   relations du domaine) reçoit chaque demande (`onRequest`) et dit si elle la prend ; elle
//   l'exécute alors dans le domaine puis redessine, toujours sans `apply()`. Celles qu'elle
//   ne prend pas sont refusées, avec son message (`refusedNote`). Le double-clic sur un
//   élément du dessin lui est remis (`onOpen`) à la place du renommage du composant.
// - Recherche d'une boîte ou d'une relation (Ctrl/Commande + F) et recadrage :
//   `DiagramFrame`, commun à tous les diagrammes. L'élément trouvé est sélectionné comme
//   par un clic (`urban-class-select`). La recherche est confiée à Ossie (délégué `search`,
//   urban-class 1.0.0) : une boîte par référence est aussi trouvée par le nom de l'objet
//   vers lequel elle pointe (`classLinkedSearch`).
// Le thème suit celui d'Ossie par le raccord `--urban-class-*` de styles.css.

interface Props {
  mermaid: string
  extend: ClassExtend | null
  /** Change à chaque rechargement demandé, même si le texte et l'annexe sont les mêmes :
   *  le contenu des boîtes par référence est alors résolu de nouveau. */
  version?: string
  /** Nom de la zone, pour les lecteurs d'écran. */
  label: string
  readOnly?: boolean
  /** De quoi résoudre une boîte par référence : rend le JSON Schema de l'objet pointé. */
  resolver?: ClassSchemaResolver
  /** À chaque sélection dans le dessin (vide : désélection). `afterMove` : c'est la
   *  sélection que le composant fait de la boîte qu'on vient de glisser. */
  onSelect?: (items: ClassItem[], how: { afterMove: boolean }) => void
  /** Après chaque déplacement de boîte (jamais en lecture seule) : seule la mise en page a
   *  changé, la page lit les places dans l'élément (`getModel()`). */
  onChange?: () => void
  /** Quand l'utilisateur trace un lien (jamais en lecture seule) : le composant n'écrit
   *  rien, la page décide. */
  onConnect?: (detail: ClassConnectDetail) => void
  /** Une demande de changer la structure (jamais en lecture seule) : `true` si la page la
   *  prend (elle l'exécute elle-même), `false` pour la refuser. Absent : tout est refusé. */
  onRequest?: (request: ClassRequestDetail) => boolean
  /** Le message d'une demande refusée ; absent : « le diagramme est une vue ». */
  refusedNote?: string
  /** Double-clic sur un élément du dessin (boîte, relation…) : son identifiant. Présent,
   *  le double-clic n'atteint plus le composant (pas de renommage sur place). */
  onOpen?: (id: string) => void
  /** Une fois le diagramme ouvert : l'élément (export, positions). */
  onReady?: (element: UrbanClassElement) => void
}

interface Unresolved {
  id: string
  message: string
}

/** L'annexe `extend` avec, pour chaque boîte qu'elle décrit, la place qu'elle occupe en ce
 * moment dans `element` : un rechargement garde ainsi le dessin tel qu'il est (les boîtes
 * nouvelles sont placées par le composant sous les autres). Rien n'est stocké. */
export function withCurrentPositions(element: UrbanClassElement, extend: ClassExtend): ClassExtend {
  let places: Map<string, { x: number; y: number }>
  try {
    places = new Map(element.getModel().boxes.map((box) => [box.id, box.position]))
  } catch {
    // Aucun diagramme chargé : rien à garder.
    return extend
  }
  const items = { ...extend.items }
  for (const [id, entry] of Object.entries(items)) {
    const place = places.get(id)
    if (place) items[id] = { ...entry, position: { x: place.x, y: place.y } }
  }
  return { ...extend, items }
}

/** L'identifiant de l'élément du dessin sous un événement venu de l'ombre du composant. */
function itemUnder(event: Event): string | null {
  for (const target of event.composedPath()) {
    if (target instanceof Element && target.hasAttribute('data-item-id')) return target.getAttribute('data-item-id')
  }
  return null
}

export function ClassDiagram({ mermaid, extend, version, label, readOnly = true, resolver, onSelect, onChange, onConnect, onRequest, refusedNote, onOpen, onReady }: Props) {
  const { t } = useTranslation()
  const host = useRef<HTMLDivElement | null>(null)
  const element = useRef<UrbanClassElement | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [opened, setOpened] = useState(0)
  const [navigator, setNavigator] = useState<DiagramNavigator | null>(null)
  const [unresolved, setUnresolved] = useState<Unresolved[]>([])
  const [refused, setRefused] = useState(false)
  // Vrai le temps de la tâche qui suit un déplacement (voir `afterMove`).
  const moving = useRef(false)
  // Les rappels changent à chaque rendu : on garde les derniers sans recréer l'élément.
  const latest = useRef({ resolver, onSelect, onChange, onConnect, onRequest, onOpen, onReady })
  latest.current = { resolver, onSelect, onChange, onConnect, onRequest, onOpen, onReady }

  useEffect(() => {
    let cancelled = false
    const container = host.current
    const stop = new AbortController()
    setError(null)
    loadUrbanClass()
      .then(() => {
        if (cancelled || !container) return
        const created = document.createElement(CLASS_TAG) as UrbanClassElement
        // Avant `readonly` : l'élément ne doit jamais être modifiable par le composant seul.
        created.structure = 'host'
        created.toolbox = 'none'
        created.readonly = readOnly
        // Le délégué est posé une fois : il suit le `resolver` courant de la page.
        created.schemaResolver = (reference) => {
          const resolve = latest.current.resolver
          return resolve ? resolve(reference) : Promise.reject(new Error(t('classDiagramNoResolver')))
        }
        // `delegates` réunit les délégués (1.0.0) : la recherche s'ajoute au précédent.
        const linked = classLinkedSearch()
        created.delegates = { ...created.delegates, search: linked.delegate }
        created.addEventListener(CLASS_SELECT_EVENT, (event) => {
          const onSelect = latest.current.onSelect
          if (!onSelect) return
          event.preventDefault()
          const detail = (event as CustomEvent<ClassSelectDetail>).detail
          onSelect(detail?.items ?? [], { afterMove: moving.current })
        })
        created.addEventListener(CLASS_REQUEST_EVENT, (event) => {
          // La structure appartient à l'hôte (2edcc93e) : jamais `apply()`. La page en prend
          // une partie (9493835b) ; le reste est refusé.
          event.preventDefault()
          const detail = (event as CustomEvent<ClassRequestDetail>).detail
          const taken = detail ? (latest.current.onRequest?.(detail) ?? false) : false
          setRefused(!taken)
        })
        created.addEventListener(CLASS_CHANGE_EVENT, () => {
          setRefused(false)
          moving.current = true
          queueMicrotask(() => {
            moving.current = false
          })
          latest.current.onChange?.()
        })
        created.addEventListener(CLASS_CONNECT_EVENT, (event) => {
          // Le composant n'ajoute pas la relation : la structure appartient à l'hôte.
          event.preventDefault()
          const detail = (event as CustomEvent<ClassConnectDetail>).detail
          if (detail) latest.current.onConnect?.(detail)
        })
        created.addEventListener(CLASS_ERROR_EVENT, (event) => {
          const detail = (event as CustomEvent<ClassErrorDetail>).detail
          if (detail?.code !== CLASS_REFERENCE_UNRESOLVED || !detail.id) return
          const found = { id: detail.id, message: detail.message }
          setUnresolved((list) => [...list.filter((u) => u.id !== found.id), found])
        })
        container.replaceChildren(created)
        element.current = created
        // Le double-clic est pris avant le composant (phase de capture, au-dessus de son
        // ombre) quand la page l'ouvre elle-même : rien n'est renommé sur place.
        container.addEventListener(
          'dblclick',
          (event) => {
            const open = latest.current.onOpen
            const id = open ? itemUnder(event) : null
            if (!open || !id) return
            event.stopPropagation()
            event.preventDefault()
            open(id)
          },
          { capture: true, signal: stop.signal },
        )
        setOpened((n) => n + 1)
        setNavigator(classNavigator(created, linked))
      })
      .catch((e: unknown) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e))
      })
    return () => {
      cancelled = true
      stop.abort()
      element.current = null
      setNavigator(null)
      container?.replaceChildren()
    }
    // `t` ne change pas la façon de créer l'élément.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [readOnly])

  useEffect(() => {
    const current = element.current
    if (!current || opened === 0) return
    setUnresolved([])
    setError(null)
    try {
      current.setSource({ mermaid, extend })
    } catch (e) {
      // Un Mermaid illisible est montré par le composant ; seule une annexe qu'il ne sait
      // pas lire arrive ici.
      setError(e instanceof Error ? e.message : String(e))
      return
    }
    latest.current.onReady?.(current)
  }, [mermaid, extend, version, opened])

  const names = unresolved.map((u) => extend?.items[u.id]?.reference?.nom ?? u.id)
  return (
    <>
      <ErrorList messages={error ? [t('classDiagramError', { message: error })] : []} />
      {unresolved.length > 0 ? (
        <p className="banner" role="alert">
          {t('classDiagramUnresolved', { count: unresolved.length, names: names.join(', ') })}
        </p>
      ) : null}
      {refused ? (
        <p className="muted small" role="status">
          {refusedNote ?? t('classDiagramStructureRefused')}
        </p>
      ) : null}
      <DiagramFrame className="class-diagram" label={label} hostRef={host} navigator={navigator} />
    </>
  )
}
