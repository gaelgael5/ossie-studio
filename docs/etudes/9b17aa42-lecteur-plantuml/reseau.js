// Témoin réseau de la démonstration : liste toute ressource chargée hors de l'origine de
// la page (script, image, fetch…). Attendu : zéro. Le script de capture coupe en plus le
// réseau extérieur et le vérifie de son côté.

export function surveillerReseau(badge) {
  const exterieures = new Set()
  const verifier = (entrees) => {
    for (const e of entrees) {
      try {
        const u = new URL(e.name, location.href)
        if (u.origin !== location.origin && !/^(data|blob):/.test(u.protocol)) exterieures.add(u.href)
      } catch { /* nom non URL : ignoré */ }
    }
    afficher()
  }
  const afficher = () => {
    const n = exterieures.size
    badge.className = 'reseau ' + (n === 0 ? 'ok' : 'ko')
    badge.textContent = n === 0
      ? 'Requêtes hors de cette page : 0 (aucun service de rendu, aucun CDN)'
      : `Requêtes hors de cette page : ${n} — ${[...exterieures].join(', ')}`
  }
  verifier(performance.getEntriesByType('resource'))
  new PerformanceObserver((liste) => verifier(liste.getEntries())).observe({ type: 'resource', buffered: true })
  return () => [...exterieures]
}
