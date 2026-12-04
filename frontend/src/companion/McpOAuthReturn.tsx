import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router-dom'
import { translateError } from '../errors'
import { ErrorList } from '../components/ErrorList'

// Retour du parcours OAuth d'un MCP supplémentaire (ticket e1c4c9ae) : une fois la
// personne identifiée chez l'éditeur du MCP, le serveur ramène son navigateur sur la page
// d'où elle est partie, avec `mcp_connected` (l'identifiant du MCP) ou `mcp_error` (un
// code d'erreur) dans l'adresse. Le message est lu une fois, puis retiré de l'adresse —
// comme pour la liaison d'un compagnon (`CompanionLinks`). Aucun jeton ne passe par là.

const PARAMS = ['mcp_connected', 'mcp_error']
// L'adresse peut avoir été écrite par n'importe qui : seuls les refus de ce parcours
// s'affichent, tout autre texte devient l'échec générique.
const KNOWN = /^companion_mcp_[a-z_]+$/

export function McpOAuthReturn({ labelOf }: { labelOf: (id: string) => string | undefined }) {
  const { t } = useTranslation()
  const [params, setParams] = useSearchParams()
  const connected = params.get('mcp_connected')
  const failed = params.get('mcp_error')
  if (!connected && !failed) return null
  const dismiss = () => {
    const next = new URLSearchParams(params)
    for (const name of PARAMS) next.delete(name)
    setParams(next, { replace: true })
  }
  const label = connected ? labelOf(connected) : undefined
  const code = failed && KNOWN.test(failed) ? failed : 'companion_mcp_oauth_failed'
  return (
    <div className="stack-tight" role="group" aria-label={t('companionMcpOAuthReturn')}>
      {failed ? (
        <ErrorList messages={[translateError(t, { error: code, error_args: {} })]} />
      ) : (
        <p role="status" className="info-note">
          {label ? t('companionMcpOAuthConnected', { label }) : t('companionMcpOAuthConnectedUnknown')}
        </p>
      )}
      <div className="row">
        <button type="button" className="btn-link" onClick={dismiss}>
          {t('close')}
        </button>
      </div>
    </div>
  )
}
