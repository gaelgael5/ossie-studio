import type { ReactElement } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { WelcomeState } from '../apiClient'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { PageHeader } from '../components/PageHeader'
import { errorMessages } from '../errors'
import { useWorkspace } from '../workspace'

// Page de bienvenue à la première entrée (epic 0b93ce3a, ticket def81316). Gael,
// 04/12/2026 : « Quand un utilisateur d'un domaine arrive pour la première fois, que
// voit-il ? » — les espaces que son domaine (et toute autre origine) lui ouvre, ou
// « demandez l'accès ». Une seule fois par compte : l'état « vue » est en base, pas dans
// le navigateur (la personne peut changer de poste).

export const WELCOME_KEY = ['welcome']

/** À l'accueil : la page de bienvenue tant qu'elle n'a pas été vue, l'accueil ensuite.
 * Tant que l'état n'est pas lu, ou s'il ne se lit pas, l'accueil habituel s'affiche : la
 * bienvenue ne doit jamais bloquer l'entrée. */
export function WelcomeGate({ children }: { children: ReactElement }) {
  const welcome = useQuery({ queryKey: WELCOME_KEY, queryFn: () => api.getWelcome() })
  return welcome.data?.show ? <WelcomePage state={welcome.data} /> : children
}

export function WelcomePage({ state }: { state: WelcomeState }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const ws = useWorkspace()
  const seen = useMutation({
    mutationFn: () => api.markWelcomeSeen(),
    onSuccess: () => queryClient.setQueryData<WelcomeState>(WELCOME_KEY, { show: false, domain: null, spaces: [] }),
  })
  const done = () => {
    if (!seen.isPending && !seen.isSuccess) seen.mutate()
  }
  return (
    <main className="stack">
      <PageHeader title={t('welcomeTitle')} />
      <ErrorList messages={seen.error ? errorMessages(t, seen.error) : []} />
      {state.spaces.length === 0 ? (
        <p className="info-note">{t('welcomeNoSpace')}</p>
      ) : (
        <section className="panel stack stack-tight">
          <p>{state.domain ? t('welcomeDomainIntro', { domain: state.domain }) : t('welcomeIntro')}</p>
          <ul className="list-plain stack stack-tight">
            {state.spaces.map((s) => (
              <li key={s.space_id}>
                {/* Ouvrir l'espace : le sélecteur du bandeau le suit ; la visite vaut « vue ». */}
                <Link
                  to={`/spaces/${encodeURIComponent(s.space_id)}`}
                  onClick={() => {
                    ws.setSpace(s.space_id)
                    done()
                  }}
                >
                  {t('welcomeSpaceLine', { space: s.space, profile: s.profile })}
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
      <div className="row">
        <BusyButton type="button" className="btn btn-primary" busy={seen.isPending} busyText={t('loading')} onClick={done}>
          {t('welcomeContinue')}
        </BusyButton>
      </div>
    </main>
  )
}
