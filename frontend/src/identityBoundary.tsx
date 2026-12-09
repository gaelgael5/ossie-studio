import { Fragment, useLayoutEffect, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useSession } from './hooks'

/** Clés du stockage local qui appartiennent à la personne connectée sans porter son adresse. */
const PERSON_STORAGE_KEYS = ['ossie.space', 'ossie.branch']

function forgetStoredPerson(): void {
  for (const key of PERSON_STORAGE_KEYS) {
    try {
      localStorage.removeItem(key)
    } catch {
      // Stockage indisponible (navigation privée…) : rien n'y a été rangé.
    }
  }
}

/**
 * Frontière d'identité de l'onglet (ticket a351fa03) : dès que la personne de la session
 * change (déconnexion, session expirée, autre compte connecté par-dessus), le cache des
 * requêtes est vidé — sauf la session elle-même, dont l'écran de connexion dépend — avec
 * l'espace et la branche mémorisés, puis tout ce qui est en dessous est remonté.
 *
 * Un seul point qui réagit à l'adresse de la session, plutôt qu'un geste dans chacun des
 * quatre chemins de connexion et de déconnexion : il couvre aussi l'expiration, qui n'en
 * passe par aucun. Écarté : mettre l'adresse dans les clés de requête (une centaine de
 * clés, la suivante écrite sans elle rouvrirait la fuite) et `invalidateQueries`, qui
 * laisse les données affichées jusqu'au retour de la relecture, et pour toujours si elle
 * échoue. Le remontage est nécessaire : un observateur monté garde la donnée d'une requête
 * retirée du cache tant qu'il ne se re-rend pas, et l'état de `WorkspaceProvider`
 * (espace, branche) survivrait.
 */
export function IdentityBoundary({ children }: { children: ReactNode }) {
  const session = useSession()
  const queryClient = useQueryClient()
  // undefined : session pas encore lue ; null : personne de connecté ; sinon l'adresse.
  const identity = session.data ? (session.data.authenticated ? (session.data.user?.email ?? '') : null) : undefined
  const [shownFor, setShownFor] = useState<string | null | undefined>(identity)
  const [generation, setGeneration] = useState(0)

  // Première lecture de la session : rien n'appartient encore à une autre personne.
  if (shownFor === undefined && identity !== undefined) setShownFor(identity)
  const switching = shownFor !== undefined && identity !== undefined && identity !== shownFor

  // Avant la peinture (effet de mise en page) : l'ancienne arborescence est déjà démontée
  // (rendu à vide ci-dessous), la nouvelle ne lit le cache qu'une fois vidé.
  useLayoutEffect(() => {
    if (!switching) return
    queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== 'session' })
    forgetStoredPerson()
    setShownFor(identity)
    setGeneration((g) => g + 1)
  }, [switching, identity, queryClient])

  if (switching) return null
  return <Fragment key={generation}>{children}</Fragment>
}
