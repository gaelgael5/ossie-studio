import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { api, type SessionUser } from '../apiClient'
import { useAppTitle } from '../components/Brand'
import { ErrorList } from '../components/ErrorList'
import { useNoSpace } from '../components/NoSpaceNote'
import { PageHeader } from '../components/PageHeader'
import { errorMessages } from '../errors'
import { FirstSteps, FirstStepsWithoutSpace } from '../home/FirstSteps'
import { RecentItems } from '../home/RecentItems'
import { WaitingWork } from '../home/WaitingWork'
import { REMARKS_CAPABILITY } from '../remarks/RemarksProvider'
import { useWorkspace } from '../workspace'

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
        {/* Pas de boutons vers les réglages (Gael, 13/12/2026 : « retire les boutons sur la page
            d'accueil ») : ils sont dans le menu de l'utilisateur, la gouvernance dans le sien. */}
        <HomeWork capabilities={capabilities} />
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

/** Ce qui attend la personne dans l'espace choisi dans la barre, et par quoi commencer
 * (Gael, 30/12/2026). Rien tant que la liste des espaces n'est pas lue. */
function HomeWork({ capabilities }: { capabilities: string[] }) {
  const { t } = useTranslation()
  const ws = useWorkspace()
  const { canCreate, text } = useNoSpace()
  const spaceId = ws.knownSpaceId
  if (spaceId === undefined) return null
  if (spaceId === null) {
    // Liste illisible et aucun espace retenu : dire « aucun espace » serait faux.
    if (ws.spacesError) return <ErrorList messages={errorMessages(t, ws.spacesError)} />
    return canCreate ? (
      <div className="home-blocks">
        <FirstStepsWithoutSpace />
      </div>
    ) : (
      <div className="empty-note">{text}</div>
    )
  }
  // Juste après un changement d'espace, la branche retenue peut être celle de l'ancien.
  const branchId = ws.branches.some((b) => b.id === ws.branchId) ? ws.branchId : null
  return (
    <div className="home-blocks">
      <FirstSteps key={`steps-${spaceId}`} spaceId={spaceId} />
      <WaitingWork spaceId={spaceId} branchId={branchId} canReadRemarks={capabilities.includes(REMARKS_CAPABILITY)} />
      <RecentItems spaceId={spaceId} />
    </div>
  )
}
