import { type ReactElement, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api } from '../apiClient'
import type { CompanionPersonalization, CompanionPersonalizationInput } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { PageHeader } from '../components/PageHeader'
import {
  PersonalInstructionsSection,
  personalInstructionsTooLong,
} from '../companion/personalization/PersonalInstructionsSection'
import { RoleSection } from '../companion/personalization/RoleSection'
import { SkillsSection, publicSkillIds, sameSkillIds } from '../companion/personalization/SkillsSection'
import { McpSection } from '../companion/personalization/McpSection'
import { PersonalKeysSection } from '../companion/personalization/PersonalKeysSection'
import { draftOf, type PersonalizationDraft, type SectionProps } from '../companion/personalization/sections'
import { UnsavedProvider, useUnsaved } from '../referentiels/unsaved'
import { useFormEdits } from '../formEdits'

// Page personnelle « Personnalisation du compagnon » (epic « Compagnons — lot 2 », ticket
// 89ec7140 ; Gael : « Un utilisateur choisit un rôle. Dans sa page de personnalisation il
// voit en lecture seule le rôle qu'il a choisi et peut ajouter une personnalisation. »).
// À côté de « Mes connexions agents », où l'on relie son compte et choisit le profil agent.
//
// Toujours la personnalisation de la personne connectée : aucun compte n'est désigné,
// ni dans l'adresse ni dans les appels. Enregistrer ne touche pas à la conversation en
// cours : les consignes sont lues à l'ouverture d'une session du compagnon.

// Clé « compan… » : le volet du compagnon ne la relit pas après une écriture (voir
// `refreshScreen` dans CompanionProvider).
const QUERY_KEY = ['companion-personalization']

// Les sections de la page, dans l'ordre. Les tickets suivants de l'epic (skills cochées,
// MCP activés) ajoutent ici leur composant : voir `sections.ts`.
// Clés personnelles des connexions de modèles : ticket cbcd24b2.
const SECTIONS: ((props: SectionProps) => ReactElement | null)[] = [
  RoleSection,
  PersonalInstructionsSection,
  SkillsSection,
  McpSection,
  PersonalKeysSection,
]

export function CompanionPersonalizationPage() {
  const { t } = useTranslation()
  const mine = useQuery({ queryKey: QUERY_KEY, queryFn: api.getMyCompanionPersonalization })
  return (
    <main>
      <PageHeader
        title={t('companionPersonalizationTitle')}
        subtitle={t('companionPersonalizationIntro')}
        actions={
          <Link to="/agent-connections" className="btn btn-sm">
            {t('navAgentConnections')}
          </Link>
        }
      />
      <div className="page-body stack">
        <ErrorList messages={mine.error ? errorMessages(t, mine.error) : []} />
        {mine.data ? (
          <UnsavedProvider>
            <PersonalizationForm data={mine.data} />
          </UnsavedProvider>
        ) : mine.isLoading ? (
          <p className="muted">{t('loading')}</p>
        ) : null}
      </div>
    </main>
  )
}

function PersonalizationForm({ data }: { data: CompanionPersonalization }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  // Seuls les champs modifiés sont gardés, par-dessus la dernière lecture (`useFormEdits`,
  // ticket 83b95514) : une relecture ne les efface pas, un champ non touché la suit (par
  // exemple un rôle supprimé entre-temps par un administrateur).
  const [saved, setSaved] = useState(false)
  const stored = draftOf(data)
  const form = useFormEdits<PersonalizationDraft>(stored)
  const edited = form.values
  // Un rôle qui n'est plus au catalogue vaut « aucun rôle ».
  const draft: PersonalizationDraft = {
    ...edited,
    role_id: data.roles.some((r) => r.id === edited.role_id) ? edited.role_id : null,
    // Une skill retirée du catalogue n'est plus cochée (ticket e79a0079).
    skill_ids: publicSkillIds(data, edited.skill_ids),
  }
  // N'est envoyé que ce qui change : changer de rôle ne touche pas aux consignes
  // personnelles, et inversement.
  const changes: CompanionPersonalizationInput = {
    ...(draft.role_id !== stored.role_id ? { role_id: draft.role_id } : {}),
    ...(draft.personal_instructions !== stored.personal_instructions
      ? { personal_instructions: draft.personal_instructions }
      : {}),
    ...(sameSkillIds(draft.skill_ids, stored.skill_ids) ? {} : { skill_ids: draft.skill_ids }),
  }
  const dirty = Object.keys(changes).length > 0
  const saveable = !personalInstructionsTooLong(draft, data)
  const save = useMutation({
    mutationFn: ({ body }: { sent: Partial<PersonalizationDraft>; body: CompanionPersonalizationInput }) =>
      api.saveMyCompanionPersonalization(body),
    onSuccess: (next, { sent }) => {
      queryClient.setQueryData(QUERY_KEY, next)
      // Seules les modifications envoyées sont retirées : une frappe faite pendant l'envoi
      // reste, et la garde la signale (cause D, ticket 3ec1604d).
      form.settle(sent)
      setSaved(true)
      // Le rôle choisi porte peut-être sa propre règle de choix du moteur (ticket
      // ecde63ad) : le volet relit ses choix, sans attendre un refus à l'envoi.
      void queryClient.invalidateQueries({ queryKey: ['companion-choice'] })
    },
    // Refus (rôle supprimé pendant que la page était ouverte…) : le catalogue est relu,
    // la saisie est gardée.
    onError: () => void queryClient.invalidateQueries({ queryKey: QUERY_KEY }),
  })
  const submit = () => save.mutateAsync({ sent: form.sending(), body: changes })
  // Sortir de la page avec des modifications non enregistrées : la question est posée.
  useUnsaved(
    'companion-personalization',
    { label: t('companionPersonalizationTitle'), dirty, saveable },
    submit,
    form.discard,
  )
  const change = (patch: Partial<PersonalizationDraft>) => {
    for (const field of Object.keys(patch) as (keyof PersonalizationDraft)[]) form.set(field, patch[field]!)
    setSaved(false)
    // Pendant l'envoi, l'état de l'enregistrement est gardé : son issue reste affichée.
    if (!save.isPending) save.reset()
  }
  return (
    <form
      className="stack"
      onSubmit={(e) => {
        e.preventDefault()
        if (dirty && saveable) void submit().catch(() => {})
      }}
    >
      {SECTIONS.map((Section, index) => (
        // Liste fixe, jamais réordonnée : le rang suffit comme clé.
        <Section key={index} data={data} draft={draft} onChange={change} />
      ))}
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      {saved && !dirty ? (
        <p role="status" className="info-note">
          {t('companionPersonalizationSaved')}
        </p>
      ) : null}
      <div className="row">
        <BusyButton
          type="submit"
          className="btn btn-primary"
          busy={save.isPending}
          busyText={t('companionPersonalizationSaveBusy')}
          disabled={!dirty || !saveable}
        >
          {t('companionPersonalizationSave')}
        </BusyButton>
      </div>
    </form>
  )
}
