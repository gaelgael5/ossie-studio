import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api } from '../apiClient'
import { CREDENTIAL_ANCHOR } from '../components/CredentialBlock'
import { NEW_SPACE_PARAM, useNoSpace } from '../components/NoSpaceNote'
import { NEW_DEFINITION_PATH } from '../definitions/paths'
import { useSpaceCapabilities } from '../spaceCapabilities'

// Les étapes de départ (Gael, 30/12/2026) : par quoi commencer sur une installation neuve.
// Quatre, dans cet ordre : créer un espace, choisir sa branche de base, enregistrer son jeton
// personnel, créer un premier élément et le publier. Elles restent jusqu'à la première
// publication fusionnée dans l'espace, par qui que ce soit, puis disparaissent pour tous.
//
// L'étape 4 ouvre une définition, pas un objet de la cartographie : un espace neuf n'a aucun
// type, et un objet en demande un d'abord.

interface Step {
  key: string
  label: string
  done: boolean
  /** Où l'étape se fait ; null : elle attend une étape précédente. */
  to: string | null
}

/** Sans espace, pour qui peut en créer un : les quatre étapes, la première ouverte. */
export function FirstStepsWithoutSpace() {
  const { t } = useTranslation()
  return (
    <StepList
      steps={[
        { key: 'space', label: t('homeStepSpace'), done: false, to: `/spaces?${NEW_SPACE_PARAM}=1` },
        { key: 'branch', label: t('homeStepBranch'), done: false, to: null },
        { key: 'token', label: t('homeStepToken'), done: false, to: null },
        { key: 'publish', label: t('homeStepPublish'), done: false, to: null },
      ]}
    />
  )
}

/** Dans un espace jamais publié : où l'on en est. Rien tant que tout n'est pas lu, ni si une
 * lecture échoue : une étape faite montrée « à faire » enverrait refaire ce qui l'est déjà. */
export function FirstSteps({ spaceId }: { spaceId: string }) {
  const { t } = useTranslation()
  const { canCreate } = useNoSpace()
  const space = useSpaceCapabilities(spaceId)
  const published = useQuery({
    queryKey: ['space-published', spaceId],
    queryFn: () => api.spacePublished(spaceId),
    retry: false,
  })
  // La réponse gardée d'une visite précédente ne suffit pas : on revient justement de
  // publier, et les étapes reparaîtraient un instant.
  const starting = published.isSuccess && published.isFetchedAfterMount && !published.data.published
  const branches = useQuery({
    queryKey: ['branches', spaceId],
    queryFn: () => api.listBranches(spaceId),
    enabled: starting,
    retry: false,
  })
  const canPublish = space.can('spaces:publish')
  const credential = useQuery({
    queryKey: ['my-credential', spaceId],
    queryFn: () => api.myCredential(spaceId),
    enabled: starting && canPublish,
    retry: false,
  })
  if (!starting || !space.ready || !branches.isSuccess || (canPublish && !credential.isSuccess)) return null

  const hasBase = branches.data.branches.some((b) => b.kind === 'base')
  const spacePath = `/spaces/${encodeURIComponent(spaceId)}`
  // Une étape que la personne n'a pas le droit de faire ne se montre pas.
  const steps: Step[] = []
  if (canCreate) steps.push({ key: 'space', label: t('homeStepSpace'), done: true, to: null })
  if (space.can('spaces:branch')) steps.push({ key: 'branch', label: t('homeStepBranch'), done: hasBase, to: spacePath })
  if (canPublish) {
    steps.push({
      key: 'token',
      label: t('homeStepToken'),
      done: credential.data?.status === 'valide',
      // La fiche de l'espace ne montre le bloc du jeton qu'une fois la branche choisie.
      to: hasBase ? `${spacePath}#${CREDENTIAL_ANCHOR}` : null,
    })
  }
  if (canPublish && space.can('definitions:write')) {
    steps.push({ key: 'publish', label: t('homeStepPublish'), done: false, to: hasBase ? NEW_DEFINITION_PATH : null })
  }
  return steps.length > 0 ? <StepList steps={steps} /> : null
}

function StepList({ steps }: { steps: Step[] }) {
  const { t } = useTranslation()
  // Un seul lien : celui de la prochaine étape à faire.
  const next = steps.find((step) => !step.done)
  return (
    <section className="panel stack" aria-labelledby="home-steps-title">
      <h2 className="home-title" id="home-steps-title">
        {t('homeStepsTitle')}
      </h2>
      <ol className="home-steps">
        {steps.map((step, i) => (
          <li key={step.key} className={step.done ? 'home-step done' : 'home-step'}>
            <span className="home-step-mark" aria-hidden="true">
              {step.done ? <CheckMark /> : i + 1}
            </span>
            {step === next && step.to ? (
              <Link className="link-strong" to={step.to}>
                {step.label}
              </Link>
            ) : (
              <span>{step.label}</span>
            )}
            {step.done ? <span className="sr-only">{t('homeStepDone')}</span> : null}
          </li>
        ))}
      </ol>
    </section>
  )
}

function CheckMark() {
  return (
    <svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M3.5 8.5 6.5 11.5 12.5 5" />
    </svg>
  )
}
