// Ce que rend le lecteur PlantUML (ticket docflow 035c5fe0) : des codes, traduits par
// l'interface (`plantumlRender.*`), jamais des phrases. `line` : ligne du texte du
// diagramme (1 pour `@startuml`), 0 si l'avertissement vaut pour tout le diagramme.

export type PlantUmlWarningCode =
  | 'url_include_replaced'
  | 'url_include_dropped'
  | 'remote_theme_dropped'
  | 'include_missing'
  | 'sdl_shapes_simplified'
  | 'remote_content_removed'
  | 'emoji_not_embedded'

export interface PlantUmlWarning {
  code: PlantUmlWarningCode
  line: number
  /** Valeurs du message : `library`, `url`, `path`, `count`… */
  params: Record<string, string | number>
}

export type PlantUmlErrorCode =
  | 'unsupported_kind'
  | 'kind_not_recognized'
  | 'syntax'
  | 'include_failed'
  | 'library_not_embedded'
  | 'theme_missing'
  | 'engine_failed'
  | 'timeout'

export interface PlantUmlError {
  code: PlantUmlErrorCode
  line: number
  params: Record<string, string | number>
}

/** Un rendu : le SVG, ou l'erreur qui l'empêche ; les avertissements dans les deux cas. */
export type PlantUmlOutcome =
  | { svg: string; warnings: PlantUmlWarning[] }
  | { error: PlantUmlError; warnings: PlantUmlWarning[] }

/** Un fichier inclus collecté (ticket eb301079) : son chemin dans la source, son texte. */
export interface PlantUmlInclude {
  path: string
  text: string
}

/** Ce que la page envoie au moteur. `origin` : le fichier d'origine du diagramme, dans la
 * source, d'où se résolvent ses `!include` relatifs. */
export interface PlantUmlRequest {
  text: string
  origin: string
  includes: PlantUmlInclude[]
}

/** Ce que le worker renvoie à la page : l'annonce qu'un rendu commence (moteur chargé, tour
 * venu), puis son résultat. Le délai d'un rendu bloqué part de l'annonce (ticket 748ad20a). */
export type PlantUmlWorkerMessage = { id: number; started: true } | { id: number; outcome: PlantUmlOutcome }
