import { Component, type ErrorInfo, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

// Périmètre d'erreur de l'écran (enabler G11). Sans lui, une exception levée pendant le
// rendu démonte toute l'application : page blanche, sans menu ni message. Deux niveaux :
// autour de la page (le menu et l'en-tête restent) et autour de toute l'application, en
// dernier recours. Une exception d'un gestionnaire d'événement ou d'une requête n'entre
// pas ici : React ne la fait pas passer par un périmètre, son traitement ne change pas.
// L'échec de chargement d'un morceau de code reste traité par `lazyChunk` (ChunkMissing).

/** Ce qui remplace la page qui a levé une exception : un message, sans trace ni chemin,
 * et un bouton pour recharger. Jamais de rechargement automatique (risque de boucle). */
export function RenderFailed() {
  const { t } = useTranslation()
  return (
    <div className="notice stack" role="alert">
      <span>{t('renderFailed')}</span>
      <div className="row">
        <button type="button" className="btn btn-sm" onClick={() => window.location.reload()}>
          {t('chunkReload')}
        </button>
      </div>
    </div>
  )
}

type Props = {
  children: ReactNode
  /** Une autre valeur remet le périmètre à zéro : changer de page réaffiche la page. */
  resetKey?: unknown
}

type State = { failed: boolean; resetKey: unknown }

export class ErrorBoundary extends Component<Props, State> {
  state: State = { failed: false, resetKey: this.props.resetKey }

  static getDerivedStateFromError(): Partial<State> {
    return { failed: true }
  }

  static getDerivedStateFromProps(props: Props, state: State): Partial<State> | null {
    return Object.is(props.resetKey, state.resetKey) ? null : { failed: false, resetKey: props.resetKey }
  }

  componentDidCatch(error: unknown, info: ErrorInfo) {
    // La trace reste dans la console du navigateur, pour qui cherche la cause.
    console.error(error, info.componentStack)
  }

  render() {
    return this.state.failed ? <RenderFailed /> : this.props.children
  }
}
