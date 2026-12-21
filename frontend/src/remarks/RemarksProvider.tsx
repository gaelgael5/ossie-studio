import { createContext, type ReactNode, useContext, useEffect, useState } from 'react'
import { useDockTab } from '../companion/CompanionProvider'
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

interface RemarksState {
  /** Le droit « Remarques » dans l'espace regardé. */
  available: boolean
  target: RemarkTarget | null
  setTarget: (target: RemarkTarget | null) => void
}

const Ctx = createContext<RemarksState | null>(null)

export function RemarksProvider({ children }: { children: ReactNode }) {
  const spaceId = useOptionalWorkspace()?.spaceId ?? null
  const caps = useSpaceCapabilities(spaceId)
  const available = caps.can(REMARKS_CAPABILITY)
  const [target, setTarget] = useState<RemarkTarget | null>(null)
  useDockTab('remarks', available)
  return <Ctx.Provider value={{ available, target, setTarget }}>{children}</Ctx.Provider>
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
