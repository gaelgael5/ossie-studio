// Côté page du lecteur PlantUML (ticket docflow 035c5fe0) : un seul Web Worker, créé au
// premier diagramme PlantUML ouvert ; il charge alors le moteur. Le SVG rendu est nettoyé
// ici (DOMPurify a besoin du DOM de la page), dans un fragment lui aussi chargé à la demande.

import type { PlantUmlOutcome, PlantUmlRequest, PlantUmlWorkerMessage } from './types'

// Le moteur rend le plus gros diagramme de l'étude en 1,5 s ; un rendu qui dépasse de loin
// ce temps est bloqué (boucle du préprocesseur) : le worker est remplacé. Le délai part du
// début réel du rendu, annoncé par le worker : le chargement du moteur et l'attente derrière
// les rendus précédents n'en font pas partie (ticket docflow 748ad20a).
const TIMEOUT_MS = 30_000

interface Waiting {
  resolve: (outcome: PlantUmlOutcome) => void
  timer?: ReturnType<typeof setTimeout>
}

let worker: Worker | null = null
let nextId = 0
const waiting = new Map<number, Waiting>()

function failAll(detail: string): void {
  const all = [...waiting.values()]
  waiting.clear()
  all.forEach(({ resolve, timer }) => {
    clearTimeout(timer)
    resolve({ error: { code: 'engine_failed', line: 0, params: { detail } }, warnings: [] })
  })
}

function reset(): void {
  worker?.terminate()
  worker = null
}

/** Le rendu `id` dure trop : il rend « timeout », le worker bloqué est arrêté, et les
 * rendus qui l'attendaient échouent en le disant. */
function expire(id: number): void {
  const entry = waiting.get(id)
  if (!entry) return
  waiting.delete(id)
  reset()
  failAll('restarted after a timeout')
  entry.resolve({ error: { code: 'timeout', line: 0, params: {} }, warnings: [] })
}

function engineWorker(): Worker {
  if (worker) return worker
  const created = new Worker(new URL('./plantuml.worker.ts', import.meta.url), { type: 'module' })
  created.onmessage = (event: MessageEvent<PlantUmlWorkerMessage>) => {
    const { id } = event.data
    const entry = waiting.get(id)
    if (!entry) return
    if ('started' in event.data) {
      entry.timer = setTimeout(() => expire(id), TIMEOUT_MS)
      return
    }
    waiting.delete(id)
    clearTimeout(entry.timer)
    entry.resolve(event.data.outcome)
  }
  created.onerror = (event) => {
    // Le worker n'a pas pu charger le moteur (fragment introuvable après une livraison…) :
    // le prochain diagramme en recrée un.
    reset()
    failAll(event.message || 'worker error')
  }
  worker = created
  return created
}

async function withCleanSvg(outcome: PlantUmlOutcome): Promise<PlantUmlOutcome> {
  if (!('svg' in outcome)) return outcome
  const { sanitizeSvg } = await import('./sanitize')
  const clean = sanitizeSvg(outcome.svg)
  const warnings = clean.removed
    ? [...outcome.warnings, { code: 'remote_content_removed' as const, line: 0, params: { count: clean.removed } }]
    : outcome.warnings
  return { svg: clean.svg, warnings }
}

/** Le dessin d'un diagramme PlantUML, nettoyé ; ou l'erreur qui l'empêche. */
export function renderPlantUml(request: PlantUmlRequest): Promise<PlantUmlOutcome> {
  const id = ++nextId
  const raw = new Promise<PlantUmlOutcome>((resolve) => {
    waiting.set(id, { resolve })
    engineWorker().postMessage({ id, request })
  })
  return raw.then(withCleanSvg)
}
