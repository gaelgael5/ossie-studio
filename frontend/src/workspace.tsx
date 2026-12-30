import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useLocation, useNavigate } from 'react-router'
import { api, setCurrentWorkspace, type GitSpace } from './apiClient'
import { useSpaceColorStyle } from './colorStyle'
import { useSession } from './hooks'

export interface WorkspaceBranch {
  id: string
  label: string
  slug: string
  kind: string
  git_ref: string
}

interface WorkspaceValue {
  spaces: GitSpace[]
  spaceId: string | null
  /** L'espace choisi, une fois vérifié : `spaceId` peut être un reste du stockage local (un
   * espace supprimé, ou que la personne ne voit plus) tant que la liste n'est pas lue.
   * Undefined : pas encore connu ; null : la personne ne voit aucun espace. Pour ce qui ne
   * doit pas partir avec un mauvais espace (le compagnon, ticket b8198b6f). */
  knownSpaceId: string | null | undefined
  /** La liste des espaces n'a pas pu être lue ; null sinon. */
  spacesError: unknown
  setSpace: (id: string) => void
  branches: WorkspaceBranch[]
  branchId: string | null
  setBranch: (id: string) => void
  ready: boolean
}

const WorkspaceContext = createContext<WorkspaceValue | null>(null)

/** Comme `useWorkspace`, sans exiger le contexte : null hors de WorkspaceProvider (le
 * volet du compagnon, rendu seul dans ses tests, joint l'espace s'il le connaît). */
export function useOptionalWorkspace(): WorkspaceValue | null {
  return useContext(WorkspaceContext)
}

export function useWorkspace(): WorkspaceValue {
  const value = useContext(WorkspaceContext)
  if (value === null) throw new Error('useWorkspace hors de WorkspaceProvider')
  return value
}

function readStored(key: string): string | null {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}
function writeStored(key: string, value: string | null): void {
  try {
    if (value) localStorage.setItem(key, value)
  } catch {
    // Stockage indisponible (navigation privée…) : simple confort, on ignore.
  }
}

/**
 * Contexte « espace de travail et branche regardés » : alimente les sélecteurs
 * de l'en-tête et les pages qui travaillent par espace/branche (Sources, et plus
 * tard Curation / Explorateur). Le choix est mémorisé localement et la branche
 * regardée est aussi enregistrée côté serveur.
 */
export function WorkspaceProvider({ children }: { children: ReactNode }) {
  const session = useSession()
  const queryClient = useQueryClient()
  const authenticated = session.data?.authenticated ?? false
  const [spaceId, setSpaceId] = useState<string | null>(() => readStored('ossie.space'))
  const [branchId, setBranchId] = useState<string | null>(() => readStored('ossie.branch'))

  // Pendant le rendu, pas dans un effet (ticket b36c6970) : React exécute les effets des
  // pages AVANT ceux de ce fournisseur, leur parent. Une page dont la clé de lecture porte
  // la branche relance sa lecture dans son propre effet ; posé dans un effet d'ici,
  // l'espace de travail des appels « /api/governance/… » était encore l'ancien, et la
  // réponse de l'ancienne branche était rangée sous la clé de la nouvelle. Écart assumé à
  // la pureté du rendu : l'affectation ne dépend que de l'état et se répète sans dommage.
  // Ne pas la remettre dans un effet, ni lire le stockage local à chaque appel (il est
  // partagé entre onglets, voir l'en-tête de `apiClient.ts`).
  setCurrentWorkspace(spaceId, branchId)

  const spacesQuery = useQuery({
    queryKey: ['spaces'],
    queryFn: api.listSpaces,
    enabled: authenticated,
    retry: false,
  })
  const spaces = useMemo(() => spacesQuery.data?.spaces ?? [], [spacesQuery.data])

  useSpaceColorStyle(session.data?.authenticated, spacesQuery.data?.spaces, spaceId)

  // Liste illisible : l'espace choisi tel quel, le serveur le vérifie de toute façon.
  let knownSpaceId: string | null | undefined
  if (spacesQuery.data === undefined) knownSpaceId = spacesQuery.isError ? spaceId : undefined
  else if (spaces.length === 0) knownSpaceId = null
  else knownSpaceId = spaces.some((s) => s.id === spaceId) ? spaceId : undefined

  const branchesQuery = useQuery({
    queryKey: ['branches', spaceId],
    queryFn: () => api.listBranches(spaceId as string),
    enabled: authenticated && !!spaceId,
    retry: false,
  })
  const branches = useMemo(() => branchesQuery.data?.branches ?? [], [branchesQuery.data])
  const viewed = branchesQuery.data?.viewed_branch_id ?? null

  // Défaut d'espace : le premier, si rien de valide n'est mémorisé.
  useEffect(() => {
    if (authenticated && spaces.length > 0 && (!spaceId || !spaces.some((s) => s.id === spaceId))) {
      setSpaceId(spaces[0].id)
    }
  }, [authenticated, spaces, spaceId])

  // Aucun espace : celui que le navigateur retenait n'existe plus pour cette personne
  // (supprimé, ou accès retiré). Le garder ouvrait les écrans sur un espace absent, en
  // erreur, au lieu de dire qu'il n'y en a aucun. Seulement sur une liste lue et vide : une
  // lecture en échec ne fait rien oublier.
  const noneListed = !spacesQuery.isError && spacesQuery.data?.spaces?.length === 0
  useEffect(() => {
    if (noneListed && spaceId) {
      setSpaceId(null)
      setBranchId(null)
    }
  }, [noneListed, spaceId])

  // Un lien vers un document porte son espace (`?espace=<slug>`, primitive
  // get_document_url, 08/12/2026) : l'espace n'est pas dans le chemin des pages. Il est
  // appliqué à l'ouverture, puis retiré de l'adresse — le sélecteur de l'en-tête reprend
  // la main.
  const location = useLocation()
  const navigate = useNavigate()
  const linkedSpace = new URLSearchParams(location.search).get('espace')
  const applied = useRef<string | null>(null)
  useEffect(() => {
    if (!linkedSpace || spaces.length === 0 || applied.current === location.key) return
    applied.current = location.key
    const target = spaces.find((s) => s.slug === linkedSpace || s.id === linkedSpace)
    if (target && target.id !== spaceId) {
      setSpaceId(target.id)
      setBranchId(null)
    }
    const rest = new URLSearchParams(location.search)
    rest.delete('espace')
    const query = rest.toString()
    navigate({ pathname: location.pathname, search: query ? `?${query}` : '' }, { replace: true })
  }, [linkedSpace, spaces, spaceId, location, navigate])

  // La branche regardée côté serveur fait foi, dès qu'elle change : sans sélecteur dans
  // l'en-tête (Gael, 07/12/2026), on la règle dans la fiche de l'espace, et la mémoire
  // locale ne doit pas la masquer. Sans branche regardée valide : la mémorisée, sinon la première.
  useEffect(() => {
    if (branches.length === 0) return
    const valid = (id: string | null) => !!id && branches.some((b) => b.id === id)
    const preferred = valid(viewed) ? viewed : valid(branchId) ? branchId : branches[0].id
    if (preferred !== branchId) setBranchId(preferred)
  }, [branches, viewed, branchId])

  useEffect(() => {
    writeStored('ossie.space', spaceId)
  }, [spaceId])
  useEffect(() => {
    writeStored('ossie.branch', branchId)
    // La gouvernance suit la branche choisie : ses écrans se relisent. Seules les lectures
    // dont la clé ne porte ni espace ni branche sont nommées ici (les autres changent de clé) ;
    // usages des tags et valeurs invalides y manquaient : ils restaient ceux de l'ancien
    // espace (ticket d0ed537b).
    void queryClient.invalidateQueries({
      predicate: (q) =>
        ['governed-tags', 'governed-tag-usages', 'invalidClassifications', 'certifications', 'schemes'].includes(
          String(q.queryKey[0]),
        ),
    })
  }, [spaceId, branchId, queryClient])

  const persistViewed = useMutation({
    mutationFn: ({ s, b }: { s: string; b: string }) => api.setViewedBranch(s, b),
  })

  const setSpace = (id: string) => {
    setSpaceId(id)
    setBranchId(null) // la branche se redéfinira depuis la liste du nouvel espace
  }
  const setBranch = (id: string) => {
    setBranchId(id)
    if (spaceId) persistViewed.mutate({ s: spaceId, b: id })
  }

  return (
    <WorkspaceContext.Provider
      value={{
        spaces,
        spaceId,
        knownSpaceId,
        spacesError: spacesQuery.error,
        setSpace,
        branches,
        branchId,
        setBranch,
        ready: authenticated && !!spaceId && !!branchId,
      }}
    >
      {children}
    </WorkspaceContext.Provider>
  )
}
