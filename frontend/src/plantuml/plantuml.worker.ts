/// <reference types="vite/client" />
// Le Web Worker du lecteur PlantUML (ticket docflow 035c5fe0) : le rendu peut prendre
// plus d'une seconde, la page reste libre pendant ce temps. Le premier diagramme
// PlantUML crée le worker et télécharge le moteur ; la suite de l'application ne le
// charge jamais.
//
// Les fichiers du moteur sont servis tels quels (`?url`), depuis l'origine d'Ossie, au
// lieu d'être repris par la construction : ils sont déjà compactés (≈ 5 Mo à eux tous),
// et les faire analyser par Rollup faisait tuer `vite build` faute de mémoire sur un
// poste de 8 Go. Ce sont des scripts autonomes (sans import), qui posent leurs variables
// globales (`Viz`, `PLANTUML_STDLIB`…) ou exportent `renderToString`.

import vizUrl from '@plantuml/core/viz-global.js?url'
import engineUrl from '@plantuml/core/plantuml.js?url'
import themesUrl from '@plantuml/core/themes.js?url'
import openiconicUrl from '@plantuml/core/openiconic.js?url'
import c4Url from './stdlib/c4.min.js?url'
import archimateUrl from './stdlib/archimate.min.js?url'
import { createEngine } from './engine'
import type { EngineModules } from './engine'
import type { PlantUmlRequest, PlantUmlWorkerMessage } from './types'

const scope = self as unknown as Record<string, unknown> & {
  postMessage(message: PlantUmlWorkerMessage): void
  onmessage: ((event: MessageEvent<{ id: number; request: PlantUmlRequest }>) => void) | null
}

function load<T>(url: string): Promise<T> {
  return import(/* @vite-ignore */ url) as Promise<T>
}

const engine = createEngine(
  scope,
  {
    viz: () => load(vizUrl),
    engine: () => load<Awaited<ReturnType<EngineModules['engine']>>>(engineUrl),
    library: (name) => load(name === 'c4' ? c4Url : archimateUrl),
    support: (name) => load(name === 'themes' ? themesUrl : openiconicUrl),
  },
  self.location.href,
)

scope.onmessage = (event) => {
  const { id, request } = event.data
  void engine
    .render(request, () => scope.postMessage({ id, started: true }))
    .then((outcome) => scope.postMessage({ id, outcome }))
}
