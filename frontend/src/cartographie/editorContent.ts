import { useCallback, useRef, useState } from 'react'
import { hashKey, useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryKey, UseQueryResult } from '@tanstack/react-query'

// Le contenu d'un diagramme dans son écran d'édition (processus, décision, séquence ;
// ticket 8e1b1bc0). L'éditeur est un composant tiers alimenté une fois : lui passer un
// autre contenu le recrée, et le dessin en cours — sa seule copie — est perdu. Or le cache
// se relit dans le dos de la personne (retour du réseau, écriture du compagnon, changement
// de vue, fusion : des invalidations générales dont d'autres écrans ont besoin). La règle
// « on ne recharge pas l'éditeur dans son dos » tient donc ici, entre le cache et l'éditeur,
// et non dans les options des lectures : `invalidateQueries` relit une lecture affichée
// quelles que soient ses options.
//
// Écarté : figer le contenu à l'ouverture pour de bon. Sans modification en cours,
// l'éditeur doit suivre le serveur — un rattachement réécrit le fichier, et un
// enregistrement parti d'un dessin resté sur l'ancien contenu déferait ce rattachement.
// Écarté aussi : écrire dans le cache ce qu'on vient d'envoyer (`setQueryData`) — les objets
// référencés et leurs noms à jour ne sont connus que du serveur.

/** Une lecture de `diagramQueries`, telle qu'un écran d'édition la passe à `useQuery`. */
interface ContentQuery<T> {
  queryKey: QueryKey
  queryFn: () => Promise<T>
  enabled?: boolean
  refetchOnWindowFocus?: boolean
  refetchOnReconnect?: boolean
}

export interface EditorContent<T> {
  /** La lecture elle-même (attente, erreur) ; son `data` suit le cache, pas l'éditeur. */
  query: UseQueryResult<T>
  /** Ce que l'éditeur doit porter : à lui passer à la place de `query.data`. Ne change que
   *  lorsque l'éditeur peut être rechargé sans rien perdre. */
  opened: T | undefined
  /** À appeler au retour d'un enregistrement réussi, dans le même tour que l'effacement de
   *  l'indicateur « modifié » : relit le contenu (le cache, partagé avec le volet de la
   *  Documentation, montre alors la version enregistrée dès la réouverture) et tient cette
   *  relecture pour ce que l'éditeur porte déjà — il n'est pas rechargé. */
  saved: () => Promise<void>
  /** Le serveur porte un autre contenu que celui de l'éditeur, gardé parce qu'il a des
   *  modifications non enregistrées : l'écran le signale (décision de Gael, ticket 8e1b1bc0). */
  changedElsewhere: boolean
  /** Passe à l'éditeur la version du serveur : ses modifications non enregistrées sont
   *  abandonnées. La confirmation est à demander avant. */
  reload: () => void
}

/**
 * `dirty` : l'éditeur porte des modifications non enregistrées. Tant que c'est vrai, une
 * relecture qui rend un autre contenu ne lui est pas passée ; sinon il la suit.
 */
export function useEditorContent<T>(options: ContentQuery<T>, dirty: boolean): EditorContent<T> {
  const queryClient = useQueryClient()
  const query = useQuery(options)
  const data = query.data
  const { queryKey } = options
  // Un autre diagramme, ou le même sur une autre branche : ce n'est pas une relecture.
  const identity = hashKey(queryKey)
  // `opened` : ce que l'éditeur a reçu ; `read` : la dernière lecture dont on a décidé.
  const [session, setSession] = useState({ identity, opened: data, read: data })
  // Posés par `saved`, hors du rendu, et seulement lus ici : la relecture qui suit un
  // enregistrement ne doit pas dépendre de l'ordre dans lequel React et le cache
  // préviennent l'écran (l'indicateur « modifié » est déjà effacé quand elle arrive).
  const rereading = useRef(0)
  const kept = useRef<T | undefined>(undefined)

  if (session.identity !== identity) {
    setSession({ identity, opened: data, read: data })
  } else if (data !== session.read) {
    if (data !== undefined && data === kept.current) {
      // La relecture d'après enregistrement : c'est ce que l'éditeur porte déjà.
      setSession({ ...session, read: data })
    } else if (!(dirty || rereading.current > 0) || session.opened === undefined || data === undefined) {
      // Rien à perdre (pas de modification en cours, ou pas encore d'éditeur) : l'éditeur
      // suit le serveur. Sinon on ne décide rien : le dessin en cours reste, et cette
      // lecture sera remplacée par celle du prochain enregistrement.
      setSession({ identity, opened: data, read: data })
    }
  }

  const saved = async () => {
    rereading.current += 1
    try {
      await queryClient.invalidateQueries({ queryKey, exact: true })
      // Relecture échouée : le cache garde l'ancien contenu, qu'une relecture réussie
      // remplacera plus tard — l'éditeur, sans modification en cours, la suivra.
      kept.current = queryClient.getQueryData<T>(queryKey)
    } finally {
      rereading.current -= 1
    }
  }

  // Décision de Gael, ticket 8e1b1bc0 : le dessin en cours est gardé ET le changement venu
  // d'ailleurs (compagnon, fusion, changement de vue) est signalé — garder sans rien dire
  // laissait « Enregistrer » écraser cette écriture sans que personne le sache. Écarté :
  // recharger d'office (interdit : le dessin non enregistré serait perdu). Pas de signal
  // pendant la relecture d'après enregistrement : son contenu est celui qu'on vient d'envoyer.
  const changedElsewhere =
    session.identity === identity &&
    session.opened !== undefined &&
    data !== undefined &&
    data !== session.read &&
    data !== kept.current &&
    rereading.current === 0
  const reload = () => setSession({ identity, opened: data, read: data })

  return { query, opened: session.identity === identity ? session.opened : data, saved, changedElsewhere, reload }
}

// L'indicateur « modifié » des mêmes écrans (ticket 8ec42b4f). Un enregistrement envoie
// une photo du dessin, prise au départ ; la personne peut dessiner pendant l'aller-retour
// (seul le bouton est désactivé). Effacer l'indicateur au retour sans regarder déclarait
// enregistrée une modification qui n'était pas partie : la garde de sortie, qui ne lit que
// lui, laissait alors quitter l'écran sans rien demander.
//
// Écarté : rendre le dessin inerte pendant l'attente — ces trois éditeurs ne sont pas
// rechargés après un enregistrement, rien n'oblige à faire attendre la personne.

export interface EditorDirty {
  dirty: boolean
  /** Une modification de la personne dans l'éditeur. */
  touch: () => void
  /** Au départ d'un enregistrement, avant de lire le dessin : le repère à rendre à `settle`. */
  mark: () => number
  /** Au retour d'un enregistrement réussi : efface l'indicateur, sauf si une modification
   *  a eu lieu depuis `mark` — elle n'est pas dans ce qui a été envoyé. */
  settle: (mark: number) => void
  /** L'éditeur vient d'être chargé, ou son diagramme supprimé : rien à enregistrer. */
  reset: () => void
}

export function useEditorDirty(): EditorDirty {
  const [dirty, setDirty] = useState(false)
  // Un compte des modifications, et non l'indicateur : il est déjà vrai au départ de
  // l'enregistrement, il ne dit pas si l'on a encore dessiné depuis.
  const changes = useRef(0)
  const touch = useCallback(() => {
    changes.current += 1
    setDirty(true)
  }, [])
  const mark = useCallback(() => changes.current, [])
  const settle = useCallback((sent: number) => {
    if (changes.current === sent) setDirty(false)
  }, [])
  const reset = useCallback(() => setDirty(false), [])
  return { dirty, touch, mark, settle, reset }
}
