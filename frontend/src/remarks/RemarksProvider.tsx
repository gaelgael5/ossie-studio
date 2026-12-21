import { createContext, type ReactNode, useCallback, useContext, useEffect, useState } from 'react'
import { useInRouterContext, useLocation, useNavigate } from 'react-router-dom'
import { useCompanion, useDockTab } from '../companion/CompanionProvider'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { useOptionalWorkspace } from '../workspace'

// Remarques sur les objets publiés (epic « Remarques », ticket 1). Le fournisseur tient
// l'objet que l'écran montre (la cible des remarques) et déclare l'onglet « Remarques »
// du volet droit, à côté du compagnon, pour qui a le droit dans l'espace regardé.

/** Le droit « Remarques » (un seul droit pour poser, lire, répondre et être tagué). */
export const REMARKS_CAPABILITY = 'remarks:use'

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
  /** La remarque à ouvrir (lien de « Mes remarques ») ; `takeLinked` la consomme. */
  linked: LinkedRemark | null
  takeLinked: (spaceId: string) => string | null
}

const Ctx = createContext<RemarksState | null>(null)

export function RemarksProvider({ children }: { children: ReactNode }) {
  const spaceId = useOptionalWorkspace()?.spaceId ?? null
  const caps = useSpaceCapabilities(spaceId)
  const available = caps.can(REMARKS_CAPABILITY)
  const [target, setTarget] = useState<RemarkTarget | null>(null)
  useDockTab('remarks', available)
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
    <Ctx.Provider value={{ available, target, setTarget, linked, takeLinked }}>
      {inRouter ? <LinkedRemarkFromAddress onLinked={setLinked} /> : null}
      {children}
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
