// Le cœur du lecteur PlantUML (ticket docflow 035c5fe0) : il tourne dans le Web Worker
// (`plantuml.worker.ts`) et dans le banc des genres (`engine.bench.test.ts`, sous Node).
//
// Décision de Gael, 14/12/2026 (étude 9b17aa42, piste B) : le moteur officiel
// @plantuml/core (licence MIT), avec Graphviz compilé (Viz.js, EPL), dans le navigateur.
// Aucun diagramme ne quitte le poste, aucune requête vers l'extérieur :
//  - `fetch`, `XMLHttpRequest`, `WebSocket`, `EventSource` et `importScripts` sont
//    remplacés dans le worker par des versions qui refusent et notent l'essai ;
//  - les bibliothèques (`!include <C4/…>`), les thèmes et les pictogrammes passent par
//    PLANTUML_STDLIB_LOADER, limité aux fichiers embarqués (imports du même paquet) ;
//  - un `!include` local passe par PLANTUML_FILE_LOADER, limité aux fichiers collectés de
//    la source (ticket eb301079).

import { installDomShim } from './domShim'
import { resolveInclude } from './includePath'
import { EMBEDDED_LIBRARIES, prepare } from './prepare'
import type { PlantUmlError, PlantUmlOutcome, PlantUmlRequest, PlantUmlWarning } from './types'

type Scope = Record<string, unknown>
type Done = () => void
type Fail = (message?: string) => void

interface PlantUmlModule {
  renderToString(
    lines: string[],
    onSuccess: (svg: string) => void,
    onError: (message: string) => void,
    options?: { dark?: boolean; maxSvgSize?: number } | null,
  ): void
}

/** Les modules du moteur, chargés à la demande. Le worker les importe du paquet ; le banc
 * les importe de même, sous Node. */
export interface EngineModules {
  /** Graphviz compilé (`viz-global.js`) : définit `Viz`, ou le rend comme module. */
  viz(): Promise<unknown>
  engine(): Promise<PlantUmlModule>
  /** Paquet d'une bibliothèque embarquée (`c4`, `archimate`). */
  library(name: string): Promise<unknown>
  /** Fichiers d'accompagnement du moteur : `themes`, `openiconic`. */
  support(name: 'themes' | 'openiconic'): Promise<unknown>
}

// Au-delà, le moteur renonce au lieu de produire un SVG géant. 8192 px par défaut : trop
// peu pour un grand diagramme de déploiement ; la page fait défiler le dessin.
const MAX_SVG_SIZE = 32768

/** Remplace dans `scope` tout ce qui peut ouvrir une connexion : chaque essai est refusé
 * et noté. Le moteur n'en a pas besoin ; c'est la garantie qu'aucun diagramme ne sort. */
export function guardNetwork(scope: Scope): string[] {
  const attempts: string[] = []
  const refuse = (what: string) => {
    attempts.push(what)
    return new Error(`network access refused: ${what}`)
  }
  scope.fetch = (input: unknown) => Promise.reject(refuse(String((input as { url?: string })?.url ?? input)))
  scope.XMLHttpRequest = class {
    open(_method: string, url: unknown) {
      throw refuse(String(url))
    }
    send() {
      throw refuse('XMLHttpRequest')
    }
  }
  scope.WebSocket = class {
    constructor(url: unknown) {
      throw refuse(String(url))
    }
  }
  scope.EventSource = scope.WebSocket
  scope.importScripts = (...urls: unknown[]) => {
    throw refuse(urls.map(String).join(' '))
  }
  return attempts
}

// Marques d'une image d'erreur dessinée par PlantUML (il rend l'erreur en SVG, avec une
// réclame de ses sponsors : on n'affiche jamais cette image, seulement notre message).
const ERROR_IMAGE = /^PlantUML version|Syntax Error\?|cannot include|Diagram not supported by this release|Cannot load theme/

function decode(text: string): string {
  return text
    .replace(/&#(\d+);/g, (_m, n: string) => String.fromCodePoint(Number(n)))
    .replace(/&#x([0-9a-f]+);/gi, (_m, n: string) => String.fromCodePoint(parseInt(n, 16)))
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&amp;/g, '&')
}

/** Les textes d'un SVG, un par élément `<text>`. */
export function svgTexts(svg: string): string[] {
  return [...svg.matchAll(/<text\b[^>]*>([\s\S]*?)<\/text>/g)].map((m) => decode(m[1].replace(/<[^>]*>/g, '')))
}

/** L'erreur que dit une image d'erreur de PlantUML. */
export function errorOfImage(texts: string[]): PlantUmlError {
  const plain = texts.join('')
  const lineMatch = /\(line (\d+)\)/.exec(plain)
  const line = lineMatch ? Number(lineMatch[1]) : 0
  const include = /cannot include (\S+)/i.exec(plain)
  if (include) return { code: 'include_failed', line, params: { target: include[1] } }
  const kind = /directive (@start\w+) is not recognized/.exec(plain)
  if (kind) return { code: 'kind_not_recognized', line, params: { directive: kind[1] } }
  if (/Cannot load theme/.test(plain)) return { code: 'theme_missing', line, params: {} }
  // Erreur de syntaxe : la ligne « <motif> (Assumed diagram type: <genre>) ».
  const reason = texts.find((t) => /Assumed diagram type|Syntax Error/.test(t))
  if (reason) {
    const m = /^(.*?)\s*\(Assumed diagram type: (\w+)\)/.exec(reason)
    return {
      code: 'syntax',
      line,
      params: { detail: (m ? m[1] : reason).replace('Syntax Error?', '').trim(), kind: m ? m[2] : '' },
    }
  }
  return { code: 'engine_failed', line, params: { detail: plain.replace(/^PlantUML version.*?\]\s*/, '').slice(0, 200) } }
}

// Formes SDL (`:texte|`, `:texte<`, `:texte>`) : la version 1.2026.10 du moteur les refuse
// dans une branche `if` ou une boucle (constaté par l'étude sur deux diagrammes d'activité
// réels). En cas de refus, on réessaie en les dessinant comme des actions simples.
const SDL_SHAPE = /^(\s*(?:#\w+)?:.*?)[|<>]\s*$/
const TAG_END = /<[^<>]*>\s*$/ // `:texte <color red>rouge</color>` : action sur plusieurs lignes

export function withoutSdlShapes(text: string): { text: string; count: number } {
  let count = 0
  const lines = text.split('\n').map((line) => {
    if ((SDL_SHAPE.test(line) && !TAG_END.test(line)) || /^\s*>\s*$/.test(line)) {
      count += 1
      return line.replace(/[|<>]\s*$/, ';')
    }
    return line
  })
  return { text: lines.join('\n'), count }
}

type Raw = { svg: string; errorTexts?: string[] } | { failure: string }

export interface Engine {
  /** `onStart` : appelé quand le rendu commence vraiment, moteur chargé et rendus
   * précédents finis. */
  render(request: PlantUmlRequest, onStart?: () => void): Promise<PlantUmlOutcome>
  /** Les essais de connexion refusés depuis le début (le banc vérifie qu'il n'y en a aucun). */
  networkAttempts(): string[]
}

export function createEngine(scope: Scope, modules: EngineModules, baseURI: string): Engine {
  const attempts = guardNetwork(scope)
  // Le rendu en cours : les rappels du moteur (fichiers, bibliothèques) s'y rapportent.
  // Les rendus passent un par un (`queue`), pour qu'un rappel ne serve pas un autre diagramme.
  let current: { files: Map<string, string>; origin: string; emoji: boolean } = {
    files: new Map(),
    origin: '',
    emoji: false,
  }
  let queue: Promise<unknown> = Promise.resolve()
  let loaded: Promise<PlantUmlModule> | null = null

  function load(): Promise<PlantUmlModule> {
    if (loaded) return loaded
    loaded = (async () => {
      // Graphviz avant le DOM : il cherche `document` pour situer son script.
      const viz = (await modules.viz()) as { default?: unknown }
      scope.PLANTUML_VIZ = scope.Viz ?? viz.default ?? viz
      installDomShim(scope, baseURI)
      scope.PLANTUML_STDLIB_LOADER = (url: string, ok: Done, err: Fail) => {
        const library = /^([\w-]+)\.min\.js$/.exec(url)
        if (library && library[1] in EMBEDDED_LIBRARIES) {
          modules.library(library[1]).then(() => ok(), (e: unknown) => err(String(e)))
        } else if (url === 'themes.js' || url === 'openiconic.js') {
          modules.support(url === 'themes.js' ? 'themes' : 'openiconic').then(() => ok(), (e: unknown) => err(String(e)))
        } else {
          // Les émojis du moteur viennent d'un jeu d'images dont la licence n'est pas
          // vérifiée : non embarqués, le dessin les omet (voir le compte rendu du ticket).
          if (url === 'emoji.js') current.emoji = true
          err(`not embedded: ${url}`)
        }
      }
      scope.PLANTUML_FILE_LOADER = (path: string, from: string | null, ok: (id: string, text: string) => void, err: Fail) => {
        const resolved = resolveInclude(from ?? current.origin, path)
        const text = resolved === null ? undefined : current.files.get(resolved)
        if (resolved === null || text === undefined) err(`not collected: ${path}`)
        else ok(resolved, text)
      }
      return modules.engine()
    })()
    loaded.catch(() => {
      loaded = null
    })
    return loaded
  }

  async function once(engine: PlantUmlModule, text: string): Promise<Raw> {
    const result = await new Promise<{ svg: string } | { failure: string }>((resolve) => {
      engine.renderToString(
        text.split('\n'),
        (svg) => resolve({ svg }),
        (message) => resolve({ failure: String(message) }),
        { maxSvgSize: MAX_SVG_SIZE },
      )
    })
    if ('failure' in result) return result
    const texts = svgTexts(result.svg)
    return ERROR_IMAGE.test(texts.join('')) ? { svg: result.svg, errorTexts: texts } : result
  }

  async function renderNow(request: PlantUmlRequest, onStart?: () => void): Promise<PlantUmlOutcome> {
    const prepared = prepare(request.text)
    const warnings: PlantUmlWarning[] = [...prepared.warnings]
    if (prepared.blocked) return { error: prepared.blocked, warnings }
    current = { files: new Map(request.includes.map((i) => [i.path, i.text])), origin: request.origin, emoji: false }
    let engine: PlantUmlModule
    try {
      engine = await load()
    } catch (e) {
      return { error: { code: 'engine_failed', line: 0, params: { detail: String(e) } }, warnings }
    }
    onStart?.()
    let raw = await once(engine, prepared.text)
    if ('errorTexts' in raw && raw.errorTexts && /Assumed diagram type: activity/.test(raw.errorTexts.join(''))) {
      const simplified = withoutSdlShapes(prepared.text)
      if (simplified.count) {
        const retry = await once(engine, simplified.text)
        if ('svg' in retry && !retry.errorTexts) {
          warnings.push({ code: 'sdl_shapes_simplified', line: 0, params: { count: simplified.count } })
          raw = retry
        }
      }
    }
    if (current.emoji) warnings.push({ code: 'emoji_not_embedded', line: 0, params: {} })
    if ('failure' in raw) {
      const unsupported = /Unsupported diagram type/.test(raw.failure)
      const error: PlantUmlError = unsupported
        ? { code: 'unsupported_kind', line: 0, params: {} }
        : { code: 'engine_failed', line: 0, params: { detail: raw.failure.slice(0, 200) } }
      return { error, warnings }
    }
    if (raw.errorTexts) return { error: errorOfImage(raw.errorTexts), warnings }
    return { svg: raw.svg, warnings }
  }

  return {
    render(request, onStart) {
      const next = queue.then(() => renderNow(request, onStart))
      queue = next.catch(() => undefined)
      return next
    },
    networkAttempts: () => [...attempts],
  }
}
