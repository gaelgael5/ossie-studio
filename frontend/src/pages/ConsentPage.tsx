import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router-dom'
import { api } from '../apiClient'
import { errorMessages, translateError } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { PageHeader } from '../components/PageHeader'

// Écran de consentement d'une connexion OAuth : un client MCP (Claude…) demande
// à agir pour la personne connectée ; elle choisit le profil agent accordé.
// Ce qui est réellement accordé = profil agent ∩ ses propres capacités.

/** Navigation de retour vers le client (isolée pour les tests). */
export const consentNavigation = {
  go: (url: string) => window.location.assign(url),
}

// `URL.hostname` garde les crochets d'une adresse IPv6.
const LOOPBACK_HOSTS = new Set(['localhost', '127.0.0.1', '[::1]'])

// Applications natives admises, schéma (avec ses deux-points, comme `URL.protocol`) →
// autorités : la même liste fermée que `NATIVE_APP_REDIRECTS` du serveur
// (`oauth/redirects.py`, où chaque entrée cite sa source publique). Décision de Gael,
// ticket 6c684154 ; l'autorité est épinglée, un schéma seul ne suffit pas.
const NATIVE_APP_REDIRECTS: ReadonlyMap<string, ReadonlySet<string>> = new Map([
  ['cursor:', new Set(['anysphere.cursor-mcp'])],
])

/**
 * Adresse de retour admise : https, http vers la boucle locale, ou une application native
 * de la liste fermée. Même règle que le serveur (`oauth/redirects.py`), à élargir avec lui.
 * Une liste de ce qui est admis, pas de ce qui est refusé : `window.location.assign`
 * exécute un `javascript:` dans l'origine d'Ossie-studio, avec la session (ticket 6c684154).
 */
function isAllowedRedirect(url: string): boolean {
  let parsed: URL
  try {
    // Sans base : une adresse relative est refusée, et le schéma lu est celui que le
    // navigateur lira (casse, espaces et tabulations compris).
    parsed = new URL(url)
  } catch {
    return false
  }
  if (parsed.protocol === 'https:') return true
  if (parsed.protocol === 'http:') return LOOPBACK_HOSTS.has(parsed.hostname)
  // Hors http(s), le navigateur ne met pas l'hôte en minuscules : on le fait, comme le
  // serveur (`urlsplit`). `cursor:sans-autorite` a un hôte vide, donc refusé.
  return NATIVE_APP_REDIRECTS.get(parsed.protocol)?.has(parsed.hostname.toLowerCase()) ?? false
}

/**
 * Où part l'autorisation, réduit à ce que la personne doit reconnaître : l'hôte (avec son
 * port) pour une adresse web, le schéma et l'autorité pour une application native. Le
 * chemin, que l'attaquant choisit librement, n'aide pas à juger (ticket M4).
 */
export function redirectDestination(url: string): string {
  try {
    const parsed = new URL(url)
    return parsed.protocol === 'https:' ? parsed.host : `${parsed.protocol}//${parsed.host}`
  } catch {
    return url
  }
}

export function ConsentPage() {
  const { t } = useTranslation()
  const [params] = useSearchParams()
  const requestId = params.get('request') ?? ''
  const [choice, setChoice] = useState('')
  const [messages, setMessages] = useState<string[]>([])
  const [leaving, setLeaving] = useState(false)

  const request = useQuery({
    queryKey: ['oauth-request', requestId],
    queryFn: () => api.oauthRequest(requestId),
    enabled: requestId !== '',
    retry: false,
  })
  const leave = (result: { redirect_url: string }) => {
    // Dernière barrière, redondante à dessein avec le refus du serveur : l'adresse vient
    // d'un client enregistré sans session, l'écran n'y navigue pas sur sa seule parole.
    if (!isAllowedRedirect(result.redirect_url)) {
      setMessages([translateError(t, { error: 'oauth_redirect_uri_refused' })])
      return
    }
    setLeaving(true)
    consentNavigation.go(result.redirect_url)
  }
  const onError = (err: unknown) => setMessages(errorMessages(t, err))
  const approve = useMutation({
    mutationFn: () => api.approveOAuthRequest(requestId, selectedId),
    onSuccess: leave,
    onError,
  })
  const deny = useMutation({ mutationFn: () => api.denyOAuthRequest(requestId), onSuccess: leave, onError })

  const data = request.data
  const profiles = data?.agent_profiles ?? []
  // Choix par défaut : le profil déjà accordé à ce client, sinon le premier.
  const selectedId =
    choice || (profiles.some((p) => p.id === data?.current_agent_profile_id) ? data?.current_agent_profile_id : '') || profiles[0]?.id || ''
  const selected = profiles.find((p) => p.id === selectedId)
  const busy = approve.isPending || deny.isPending || leaving

  if (!requestId || request.isError) {
    return (
      <main>
        <PageHeader title={t('consentTitle')} />
        <div className="empty-note">{t('consentExpired')}</div>
      </main>
    )
  }
  if (!data) {
    return (
      <main>
        <p>{t('loading')}</p>
      </main>
    )
  }

  return (
    <main className="measure">
      <PageHeader title={t('consentTitle')} subtitle={t('consentIntro', { client: data.client.name || data.client.id })} />
      <ErrorList messages={messages} />
      <section className="panel stack" aria-label={t('consentTitle')}>
        {/* Ticket M4 : le nom du client est choisi par quiconque s'enregistre (`/register` est
            anonyme) ; seule l'adresse de retour dit qui recevra l'accès. Elle passe donc devant,
            en clair, avec l'avertissement que le nom n'est pas vérifié. */}
        <div className="warn-note stack-tight" role="note">
          <p>
            {t('consentDestination')} <strong className="consent-destination">{redirectDestination(data.client.redirect_uri)}</strong>
          </p>
          <p className="small">{t('consentUnverified', { client: data.client.name || data.client.id })}</p>
        </div>
        <p className="small muted">{t('consentRedirect', { uri: data.client.redirect_uri })}</p>
        {profiles.length === 0 ? (
          <p className="info-note">{t('consentNoProfile')}</p>
        ) : (
          <fieldset className="fieldset stack-tight">
            <legend className="field-label">{t('consentProfile')}</legend>
            {profiles.map((p) => (
              <label key={p.id} className="check">
                <input
                  type="radio"
                  name="agent-profile"
                  value={p.id}
                  checked={p.id === selectedId}
                  onChange={() => setChoice(p.id)}
                />
                <span>
                  {p.name}
                  {p.description ? <span className="muted small"> — {p.description}</span> : null}
                </span>
              </label>
            ))}
          </fieldset>
        )}
        {selected ? (
          <div className="stack stack-tight">
            <span className="field-label">{t('consentGranted')}</span>
            <div className="row">
              {selected.granted.map((primitive) => (
                <span key={primitive} className="tag-chip">
                  {primitive}
                </span>
              ))}
            </div>
            {selected.withheld.length > 0 ? (
              <p className="small text-warn">{t('consentWithheld', { primitives: selected.withheld.join(', ') })}</p>
            ) : null}
          </div>
        ) : null}
        {leaving ? <p className="muted">{t('consentRedirecting')}</p> : null}
        <div className="row">
          {selected ? (
            <button type="button" className="btn btn-primary" disabled={busy} onClick={() => approve.mutate()}>
              {t('consentApprove')}
            </button>
          ) : null}
          <button type="button" className="btn" disabled={busy} onClick={() => deny.mutate()}>
            {t('consentDeny')}
          </button>
        </div>
      </section>
    </main>
  )
}
