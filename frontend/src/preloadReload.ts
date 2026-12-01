import { hasUnsavedChanges } from './referentiels/unsaved'

// Un onglet ouvert avant un redéploiement réclame des morceaux de code dont le nom
// haché n'existe plus : on recharge la page une fois pour prendre la nouvelle version
// (bug f5f5bfa9). L'horodatage évite une boucle si le morceau manque vraiment.
//
// Bug 77d48dad : jamais avec des modifications non enregistrées. Le rechargement
// déclenchait la mire « quitter la page » ; la personne restait, mais l'erreur avalée
// faisait planter l'écran. L'erreur suit alors son cours : `lazyChunk` affiche un
// message à la place de l'éditeur, et la saisie peut être enregistrée.
const KEY = 'ossie-preload-reload'

export function onPreloadError(event: Event, reload: () => void = () => window.location.reload()): void {
  if (hasUnsavedChanges()) return
  try {
    const last = Number(sessionStorage.getItem(KEY) ?? 0)
    if (Date.now() - last < 10_000) return
    sessionStorage.setItem(KEY, String(Date.now()))
  } catch {
    return
  }
  event.preventDefault()
  reload()
}
