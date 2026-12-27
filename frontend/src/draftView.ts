import { useSyncExternalStore } from 'react'

// Vue d'une branche choisie par la personne qui a un brouillon : « fusionnée »
// (la branche avec son brouillon, par défaut), « publiée » (sans le brouillon),
// « brouillon » (seulement ses objets). Préférence d'affichage, mémorisée par
// branche dans le navigateur ; sans effet sur le brouillon lui-même.
//
// À l'écran, ces vues s'appellent « Avec mes modifications », « Version publiée » et « Mes
// modifications seules » (Gael, 25/12/2026, ticket 829b452b : « Fusionnée » faisait penser à
// une fusion Git). Les commentaires du code gardent les noms courts « fusionnée »,
// « publiée » et « brouillon », comme les valeurs : la préférence mémorisée, l'API et les
// agents s'appuient dessus.

export type DraftViewMode = 'merged' | 'published' | 'draft'

const KEY = (branchId: string) => `ossie.view.${branchId}`
const BRANCH_PATH = /^\/api\/spaces\/[^/]+\/branches\/([^/?]+)\//

/** Paramètre d'adresse d'un écran ouvert par « Consulter » depuis la page de publication
 * (ticket 9ef5b36e) : l'onglet montre le contenu du brouillon, tel qu'il sera publié, même
 * si la vue « Publiée » est mémorisée pour la branche. */
export const DRAFT_CONTENT_PARAM = 'brouillon'

function draftContentAsked(): boolean {
  try {
    return new URLSearchParams(window.location.search).get(DRAFT_CONTENT_PARAM) === '1'
  } catch {
    return false
  }
}

export function readDraftView(branchId: string | null): DraftViewMode {
  if (!branchId) return 'merged'
  try {
    const value = window.localStorage.getItem(KEY(branchId))
    if (value === 'published' && draftContentAsked()) return 'merged'
    return value === 'published' || value === 'draft' ? value : 'merged'
  } catch {
    return 'merged'
  }
}

// Le choix se fait dans le menu du haut et se lit aussi dans la barre du
// brouillon (ticket e7e377b0) : un petit magasin notifie les deux.
const listeners = new Set<() => void>()

export function writeDraftView(branchId: string, mode: DraftViewMode): void {
  try {
    window.localStorage.setItem(KEY(branchId), mode)
  } catch {
    // Stockage indisponible (navigation privée) : la préférence ne survit pas.
  }
  listeners.forEach((l) => l())
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/** Vue choisie pour la branche, relue à chaque changement. */
export function useDraftView(branchId: string | null): DraftViewMode {
  return useSyncExternalStore(
    subscribe,
    () => readDraftView(branchId),
    () => 'merged',
  )
}

// Les POST qui ne modifient rien : aperçus, essais, prévisualisations, et (ticket 8c590ff2)
// vérifications, « Tester », analyses avant dépôt, recherches — chacun relu côté serveur
// (« rien n'est écrit »). La vérification des valeurs part seule à l'ouverture d'un
// référentiel : sans elle ici, la vue « Publiée » n'y tenait pas. Formes ancrées sur la fin
// du chemin, et POST seulement : un objet nommé « analyser » ou « verification » qu'on
// modifie (PUT, DELETE) reste une écriture. N'y ajouter qu'une route qui n'écrit rien,
// sinon l'écriture resterait invisible en vue « Publiée » (bug a512d8c3).
const READ_ONLY_POST = [
  /\/(apercu|essai|preview|resoudre)$/,
  /\/referentiels\/[^/]+\/valeurs\/verification$/,
  /\/imports\/[^/]+\/(rest|graphql)\/tester$/,
  /\/imports\/[^/]+\/graphql\/verification$/,
  /\/contrats\/[^/]+\/versions\/(url\/)?analyser$/,
  /\/contrats-imports\/analyser$/,
  /\/cartographie\/(processus|decisions|sequences)\/verifier$/,
  /\/sources\/[^/]+\/(openapi|diagrams)-search$/,
  /\/cartographie\/objets\/relies$/,
  // Le voisinage d'un objet, hydraté ou exporté : un modèle passager, jamais écrit.
  /\/cartographie\/voisinage\/(hydrate|export)$/,
  // Le plan d'une association de contrats : ce qu'elle ferait, sans rien écrire.
  /\/contrats\/associer\/plan$/,
  // Décision de Gael (ticket 8c590ff2) : « Vérifier maintenant » la surveillance d'une
  // source est une lecture. La route range l'état de la surveillance en base, jamais dans
  // le brouillon : rien ne serait invisible en vue « Publiée ».
  /\/sources\/[^/]+\/watch\/check$/,
]

/** Une lecture : un GET, ou un POST de `READ_ONLY_POST`. Seul endroit qui le décide : la
 * vue choisie s'applique aux lectures (`withDraftView`, ticket edb24b54 : une vérification
 * faite en POST se calculait avec le brouillon en vue « Publiée »), et seules les autres
 * requêtes, des écritures, repassent la vue en « Fusionnée » (`mergeViewBeforeWrite`). */
function isRead(path: string, method: string | undefined): boolean {
  const verb = (method ?? 'GET').toUpperCase()
  if (verb === 'GET') return true
  if (verb !== 'POST') return false
  const bare = path.split('?')[0] ?? path
  return READ_ONLY_POST.some((pattern) => pattern.test(bare))
}

/** Ajoute `view=published` aux lectures de la branche (GET, et POST qui ne font que lire)
 * quand la vue publiée est choisie : le serveur ignore alors le brouillon. Jamais à une
 * écriture : elle irait sur un contenu que la personne ne voit pas (bug a512d8c3). */
export function withDraftView(path: string, method: string | undefined): string {
  if (!isRead(path, method)) return path
  const match = BRANCH_PATH.exec(path)
  // Les routes du brouillon lui-même (…/branches/<id>/draft…) restent telles quelles.
  if (!match || /\/branches\/[^/?]+\/draft(?:[/?]|$)/.test(path)) return path
  // Une lecture qui nomme sa vue la garde : le recalcul d'un cliché à la publication lit le
  // contenu qui va être publié, quelle que soit la vue choisie à l'écran (ticket 417b9411).
  if (/[?&]view=/.test(path)) return path
  if (readDraftView(match[1] ?? null) !== 'published') return path
  return `${path}${path.includes('?') ? '&' : '?'}view=published`
}

// --- Première modification : retour en vue fusionnée (bug a512d8c3) ---------------------
// Gael : « quand l'utilisateur commence à faire ses premières modifications il faut
// automatiquement changer la vue en fusionné. » Toute écriture va dans le brouillon :
// en vue « Publiée » ou « Brouillon », l'écran ne montrerait pas ce sur quoi elle
// s'applique (un ajout se heurtait à un objet invisible). Dès qu'une écriture part
// vers une branche, la vue de cette branche repasse en « Fusionnée », et les écrans
// se relisent (les abonnés de `onAutoMerged`).

const autoMergedListeners = new Set<(branchId: string) => void>()

/** S'abonner au retour automatique en vue fusionnée (relire les écrans). */
export function onAutoMerged(listener: (branchId: string) => void): () => void {
  autoMergedListeners.add(listener)
  return () => autoMergedListeners.delete(listener)
}

/** Avant une écriture vers une branche : repasse sa vue en « Fusionnée » si besoin.
 * Rend vrai si la vue a changé. Les routes du brouillon lui-même (publier, fusionner,
 * abandonner) n'y touchent pas. */
export function mergeViewBeforeWrite(path: string, method: string | undefined): boolean {
  if (isRead(path, method)) return false
  const match = BRANCH_PATH.exec(path)
  if (!match || /\/branches\/[^/?]+\/draft(?:[/?]|$)/.test(path)) return false
  const branchId = match[1] ?? ''
  if (readDraftView(branchId) === 'merged') return false
  writeDraftView(branchId, 'merged')
  autoMergedListeners.forEach((l) => l(branchId))
  return true
}

/** Brouillon vide (publié ou abandonné) : la vue mémorisée repasse en « Fusionnée »
 * (ticket c15d4366). Le sélecteur « Vue » est masqué sans brouillon : une vue « Publiée »
 * gardée là ne pouvait plus être quittée et masquait les écritures suivantes. Appelée à
 * chaque lecture du brouillon, seul endroit qui sait qu'il est vide ; sans brouillon,
 * « Publiée » et « Fusionnée » montrent la même chose, aucune relecture n'est due. */
export function resetDraftViewWhenEmpty(branchId: string, count: number): void {
  if (count === 0 && readDraftView(branchId) !== 'merged') writeDraftView(branchId, 'merged')
}
