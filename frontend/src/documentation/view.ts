import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router-dom'
import type { DocumentationNature } from '../apiClient'
import { DOC_PARAM } from './paths'
import { NATURES } from './tree'

// La vue de l'espace Documentation, portée par l'URL (ticket ecd59686, en vue du ticket
// 0a5b6031 « retour arrière ») : document ou répertoire sélectionné, filtres, répertoires
// repliés. Un lien partagé ou une page rechargée retrouve la même vue.

export const DIR_PARAM = 'dir'
export const TEXT_PARAM = 'q'
export const NATURE_PARAM = 'nature'
/** Les répertoires repliés : l'arborescence s'ouvre dépliée, l'URL ne retient que les écarts. */
export const CLOSED_PARAM = 'replie'

export interface DocumentationView {
  /** Document ouvert (son identité) ; vide : aucun. */
  doc: string
  /** Répertoire sélectionné ; vide : la racine. Ignoré quand un document est ouvert. */
  dir: string
  text: string
  natures: DocumentationNature[]
  closed: string[]
}

function list(value: string | null): string[] {
  return (value ?? '').split(',').filter(Boolean)
}

export function readView(params: URLSearchParams): DocumentationView {
  const natures = list(params.get(NATURE_PARAM))
  return {
    doc: params.get(DOC_PARAM) ?? '',
    dir: params.get(DIR_PARAM) ?? '',
    text: params.get(TEXT_PARAM) ?? '',
    natures: NATURES.filter((n) => natures.includes(n)),
    closed: list(params.get(CLOSED_PARAM)),
  }
}

/** Écrit la vue dans les paramètres, sans toucher à ceux qui ne sont pas les siens. */
export function writeView(params: URLSearchParams, view: DocumentationView): URLSearchParams {
  const next = new URLSearchParams(params)
  const set = (key: string, value: string) => {
    if (value) next.set(key, value)
    else next.delete(key)
  }
  set(DOC_PARAM, view.doc)
  set(DIR_PARAM, view.doc ? '' : view.dir)
  set(TEXT_PARAM, view.text)
  set(NATURE_PARAM, view.natures.join(','))
  set(CLOSED_PARAM, [...view.closed].sort().join(','))
  return next
}

/**
 * La vue et de quoi la changer. Une sélection s'ajoute à l'historique (la flèche du
 * navigateur revient au document d'avant) ; un filtre ou un dépliage le remplace.
 */
export function useDocumentationView(): [DocumentationView, (patch: Partial<DocumentationView>, push?: boolean) => void] {
  const [params, setParams] = useSearchParams()
  const view = useMemo(() => readView(params), [params])
  const update = useCallback(
    (patch: Partial<DocumentationView>, push = false) => {
      setParams((current) => writeView(current, { ...readView(current), ...patch }), { replace: !push })
    },
    [setParams],
  )
  return [view, update]
}
