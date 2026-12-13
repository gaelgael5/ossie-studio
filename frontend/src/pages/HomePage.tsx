import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router-dom'
import { api, type SessionUser } from '../apiClient'
import { useAppTitle } from '../components/Brand'
import { PageHeader } from '../components/PageHeader'

const ISSUES_URL = 'https://github.com/gaelgael5/ossie-studio/issues'

export function HomePage({
  user,
  capabilities,
}: {
  user: SessionUser
  capabilities: string[]
}) {
  const { t } = useTranslation()
  const appTitle = useAppTitle()
  const navigate = useNavigate()
  const queryClient = useQueryClient()

  const logout = useMutation({
    mutationFn: () => api.logout(),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['session'] })
      navigate('/login')
    },
  })

  return (
    <main>
      <PageHeader
        title={appTitle}
        subtitle={t('homeLoggedInAs', { email: user.email, role: user.role })}
        actions={
          <button type="button" className="btn" onClick={() => logout.mutate()}>
            {t('logout')}
          </button>
        }
      />
      <div className="page-body">
        {/* Plus de boutons vers les réglages (Gael, 13/12/2026 : « retire les boutons sur la page
            d'accueil ») : ils sont dans le menu de l'utilisateur, la gouvernance dans le sien.
            Le message ne vise plus que le compte qui n'a encore aucun droit. */}
        {capabilities.length === 0 ? <div className="empty-note">{t('noAccessYet')}</div> : null}
        <p className="muted">{t('semanticSoon')}</p>
        {/* Bugs et évolutions se suivent dans les issues GitHub du projet (ticket
            6fcefecf) ; l'adresse est affichée en clair pour pouvoir la recopier. */}
        <section className="panel stack home-feedback" aria-label={t('homeFeedbackTitle')}>
          <h2>{t('homeFeedbackTitle')}</h2>
          <p>{t('homeFeedbackText')}</p>
          <a href={ISSUES_URL} target="_blank" rel="noopener noreferrer" className="link-strong mono">
            {ISSUES_URL}
          </a>
        </section>
      </div>
    </main>
  )
}
