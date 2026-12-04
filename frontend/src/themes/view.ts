import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router-dom'

// La vue de l'écran d'un thème, portée par l'URL (ticket eae7f3df, sur le modèle de
// `documentation/view.ts`, en vue du ticket « retour arrière ») : filtre texte, répertoires
// de type repliés, document local ouvert. Un lien partagé, une page rechargée ou un retour
// depuis l'écran d'un élément retrouve la même vue. Les paramètres qui ne sont pas les
// siens (celui du retour arrière, par exemple) ne sont jamais touchés.

export const TEXT_PARAM = 'q'
/** Les répertoires de type repliés : l'écran s'ouvre déplié, l'URL ne retient que les écarts. */
export const CLOSED_PARAM = 'replie'
/** Le document local au thème ouvert (son slug dans le thème). */
export const DOC_PARAM = 'doc'
/** L'affichage : les vignettes par défaut ; `liste` (Gael, 04/12/2026 : « j'aimerais bien
 *  avoir les vignettes »). */
export const LAYOUT_PARAM = 'affichage'
export const LAYOUT_LIST = 'liste'

export interface ThemeView {
  text: string
  /** Les types dont le répertoire est replié. */
  closed: string[]
  /** Document local ouvert ; vide : aucun. */
  doc: string
  /** Vignettes (par défaut) ou liste. */
  layout: 'tiles' | 'list'
}

function list(value: string | null): string[] {
  return (value ?? '').split(',').filter(Boolean)
}

export function readView(params: URLSearchParams): ThemeView {
  return {
    text: params.get(TEXT_PARAM) ?? '',
    closed: list(params.get(CLOSED_PARAM)),
    doc: params.get(DOC_PARAM) ?? '',
    layout: params.get(LAYOUT_PARAM) === LAYOUT_LIST ? 'list' : 'tiles',
  }
}

/** Écrit la vue dans les paramètres, sans toucher à ceux qui ne sont pas les siens. */
export function writeView(params: URLSearchParams, view: ThemeView): URLSearchParams {
  const next = new URLSearchParams(params)
  const set = (key: string, value: string) => {
    if (value) next.set(key, value)
    else next.delete(key)
  }
  set(TEXT_PARAM, view.text)
  set(CLOSED_PARAM, [...view.closed].sort().join(','))
  set(DOC_PARAM, view.doc)
  set(LAYOUT_PARAM, view.layout === 'list' ? LAYOUT_LIST : '')
  return next
}

/**
 * La vue et de quoi la changer. Ouvrir un document local s'ajoute à l'historique (la
 * flèche du navigateur le referme) ; un filtre ou un dépliage le remplace.
 */
export function useThemeView(): [ThemeView, (patch: Partial<ThemeView>, push?: boolean) => void] {
  const [params, setParams] = useSearchParams()
  const view = useMemo(() => readView(params), [params])
  const update = useCallback(
    (patch: Partial<ThemeView>, push = false) => {
      setParams((current) => writeView(current, { ...readView(current), ...patch }), { replace: !push })
    },
    [setParams],
  )
  return [view, update]
}

/** Le filtre texte de la liste des thèmes, lui aussi dans l'URL. */
export function useThemesFilter(): [string, (text: string) => void] {
  const [params, setParams] = useSearchParams()
  const text = params.get(TEXT_PARAM) ?? ''
  const update = useCallback(
    (value: string) => {
      setParams(
        (current) => {
          const next = new URLSearchParams(current)
          if (value) next.set(TEXT_PARAM, value)
          else next.delete(TEXT_PARAM)
          return next
        },
        { replace: true },
      )
    },
    [setParams],
  )
  return [text, update]
}
