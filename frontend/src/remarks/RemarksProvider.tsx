import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useInRouterContext, useLocation, useNavigate } from 'react-router'
import { api, type RemarkSummary } from '../apiClient'
import { useCompanion, useDockTab } from '../companion/CompanionProvider'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { useOptionalWorkspace } from '../workspace'
import { type RemarkMarks, RemarkMarksContext, isOpen, targets } from './marks'

// Remarques sur les objets publiés (epic « Remarques », ticket 1). Le fournisseur tient
// l'objet que l'écran montre (la cible des remarques) et déclare l'onglet « Remarques »
// du volet droit, à côté du compagnon, pour qui a le droit dans l'espace regardé.
//
// Ticket 2 : il charge aussi, en une seule requête, les remarques de la cible (la même
// que l'onglet, donc tenue à jour par lui) et en tire les marqueurs : le badge de la
// fiche et la pastille de chaque propriété commentée.

/** Le droit « Remarques » (un seul droit pour poser, lire, répondre et être tagué). */
export const REMARKS_CAPABILITY = 'remarks:use'

/** La clé de la liste des remarques d'un objet (partagée par l'onglet et les marqueurs). */
export function remarksKey(spaceId: string, path: string) {
  return ['remarks', spaceId, path] as const
}

/** Une propriété de l'objet qu'une remarque peut viser : son chemin dans l'objet
 * (`name`, `properties.owner`…) et son nom montré. */
export interface RemarkProperty {
  path: string
  label: string
}

/** L'objet regardé : son fichier dans l'espace (relatif à la racine), la branche dont le
 * contenu publié fait foi, son titre et les propriétés qu'une remarque peut viser. */
export interface RemarkTarget {
  spaceId: string
  branchId: string
  path: string
  title: string
  properties: RemarkProperty[]
}

/** Le filtre de l'onglet : une propriété (et ce qui est dessous), posé par un clic sur
 * sa pastille. `request` change à chaque clic : l'onglet revient à sa liste. */
export interface RemarksFilter {
  property: string | null
  request: number
}

/** Le paramètre d'adresse qui ouvre une remarque dans l'onglet (lien de « Mes remarques »,
 * ticket 4 ; `REMARK_PARAM` du serveur). L'espace vient avec `?espace=`. */
export const REMARK_PARAM = 'remarque'

/** Une remarque demandée par l'adresse, à ouvrir dès que la fiche de son espace l'affiche. */
export interface LinkedRemark {
  spaceId: string | null
  id: string
}

interface RemarksState {
  /** Le droit « Remarques » dans l'espace regardé. */
  available: boolean
  target: RemarkTarget | null
  setTarget: (target: RemarkTarget | null) => void
  /** Les remarques ouvertes de la cible que la personne voit (vide sans cible). */
  open: RemarkSummary[]
  filter: RemarksFilter
  setFilter: (property: string | null) => void
  /** Ouvre l'onglet « Remarques », filtré sur une propriété ou sur aucune. */
  show: (property: string | null) => void
  /** La remarque à ouvrir (lien de « Mes remarques ») ; `takeLinked` la consomme. */
  linked: LinkedRemark | null
  takeLinked: (spaceId: string) => string | null
}

const Ctx = createContext<RemarksState | null>(null)

export function RemarksProvider({ children }: { children: ReactNode }) {
  const spaceId = useOptionalWorkspace()?.spaceId ?? null
  const caps = useSpaceCapabilities(spaceId)
  const available = caps.can(REMARKS_CAPABILITY)
  const companion = useCompanion()
  const showTab = companion?.showTab
  const [target, setTargetState] = useState<RemarkTarget | null>(null)
  const [filter, setFilterState] = useState<RemarksFilter>({ property: null, request: 0 })
  useDockTab('remarks', available)
  // Une autre cible : le filtre d'une propriété de la précédente ne la suit pas.
  const setTarget = useCallback((next: RemarkTarget | null) => {
    setTargetState(next)
    setFilterState((f) => (f.property === null ? f : { property: null, request: f.request + 1 }))
  }, [])
  const setFilter = useCallback(
    (property: string | null) => setFilterState((f) => ({ property, request: f.request + 1 })),
    [],
  )
  const show = useCallback(
    (property: string | null) => {
      setFilter(property)
      showTab?.('remarks')
    },
    [setFilter, showTab],
  )
  // Les remarques de l'objet, en une fois (jamais une requête par propriété).
  const list = useQuery({
    queryKey: target ? remarksKey(target.spaceId, target.path) : ['remarks', 'none'],
    queryFn: () => api.listRemarks(target!.spaceId, target!.path),
    enabled: available && target !== null,
    // L'onglet lit la même liste : ouvert juste après, il ne la relit pas une seconde fois.
    staleTime: 5_000,
  })
  const remarks = list.data?.remarks
  const open = useMemo(() => (available && target && remarks ? remarks.filter(isOpen) : []), [available, target, remarks])
  const marks = useMemo<RemarkMarks | null>(
    () =>
      open.length > 0
        ? { count: (path, subtree) => open.filter((r) => targets(r, path, subtree)).length, show }
        : null,
    [open, show],
  )
  const [linked, setLinked] = useState<LinkedRemark | null>(null)
  const takeLinked = useCallback(
    (spaceId: string) => {
      if (!linked || (linked.spaceId && linked.spaceId !== spaceId)) return null
      setLinked(null)
      return linked.id
    },
    [linked],
  )
  // Hors d'un routeur (test d'un écran seul), pas d'adresse à lire.
  const inRouter = useInRouterContext()
  return (
    <Ctx.Provider value={{ available, target, setTarget, open, filter, setFilter, show, linked, takeLinked }}>
      {inRouter ? <LinkedRemarkFromAddress onLinked={setLinked} /> : null}
      <RemarkMarksContext.Provider value={marks}>{children}</RemarkMarksContext.Provider>
    </Ctx.Provider>
  )
}

/** `?remarque=<id>` (avec `?espace=<id>`) : l'onglet « Remarques » s'ouvre, et la remarque
 * s'y ouvre quand la fiche de cet espace se déclare cible (`takeLinked`). Le paramètre est
 * retiré de l'adresse, comme `?espace=`. */
function LinkedRemarkFromAddress({ onLinked }: { onLinked: (linked: LinkedRemark) => void }) {
  const location = useLocation()
  const navigate = useNavigate()
  const showTab = useCompanion()?.showTab
  const params = new URLSearchParams(location.search)
  const asked = params.get(REMARK_PARAM)
  const askedSpace = params.get('espace')
  useEffect(() => {
    if (!asked) return
    onLinked({ spaceId: askedSpace, id: asked })
    showTab?.('remarks')
    const rest = new URLSearchParams(location.search)
    rest.delete(REMARK_PARAM)
    const query = rest.toString()
    navigate({ pathname: location.pathname, search: query ? `?${query}` : '' }, { replace: true })
    // `showTab` change à chaque rendu du fournisseur du volet : seule l'adresse compte.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [asked, askedSpace, location.pathname, location.search, navigate, onLinked])
  return null
}

export function useRemarks(): RemarksState | null {
  return useContext(Ctx)
}

/** Déclare l'objet que l'écran montre comme cible des remarques ; retiré quand l'écran
 * disparaît. Sans fournisseur (tests d'une page seule) : sans effet. */
export function useRemarkTarget(target: RemarkTarget | null): void {
  const setTarget = useContext(Ctx)?.setTarget
  // Comparé par valeur : une page qui reconstruit l'objet à chaque rendu ne boucle pas.
  const key = target ? JSON.stringify(target) : ''
  useEffect(() => {
    if (!setTarget) return
    setTarget(key ? (JSON.parse(key) as RemarkTarget) : null)
    return () => setTarget(null)
  }, [setTarget, key])
}
