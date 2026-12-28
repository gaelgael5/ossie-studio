import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { globalCapabilities } from '../spaceCapabilities'
import type { CompanionSkill, CompanionSkillsAdmin } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { CreateButton } from '../components/CreatePanel'
import { ErrorList } from '../components/ErrorList'
import { ValidationBadge } from '../companion/ValidationBadge'
import { useSession } from '../hooks'
import { CompanionImportPanel } from './CompanionImportPanel'
import { useSwitchGuard, useUnsaved } from '../referentiels/unsaved'

// Catalogue des skills publiques (epic « Compagnons — lot 2 », ticket e79a0079 ; Gael :
// « Il choisit parmi les publiques (il les coche), et peut faire des propositions à
// l'admin qui les valide. »). Section du back-office des compagnons : créer, modifier,
// retirer une skill publique ; valider ou refuser une proposition.
//
// Une skill suit le format des Agent Skills (un `SKILL.md`) : un nom, une description
// qui dit au compagnon quand s'en servir, et des instructions en Markdown. Elle ne porte
// que cela : ni outils, ni fichiers, ni droits. Les instructions sont saisies dans une
// zone de texte et jamais rendues en HTML ici : ce que l'administrateur lit ou écrit est
// exactement ce que le compagnon reçoit.
// Lecture : companions:read ; le reste : companions:write.

const QUERY_KEY = ['companion-skills']
// Le formulaire ouvert déclare sa saisie à la garde de sortie (ticket 2 de l'epic « Ne jamais
// perdre une saisie ») ; le fermer ou ouvrir autre chose à sa place pose la question.
const FORM_ID = 'companion-skill-form'

export function CompanionSkills() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const readOnly = !globalCapabilities(useSession().data).includes('companions:write')
  const catalog = useQuery({ queryKey: QUERY_KEY, queryFn: api.getCompanionSkills })
  const [creating, setCreating] = useState(false)
  const [openId, setOpenId] = useState<string | null>(null)
  const [reviewId, setReviewId] = useState<string | null>(null)
  const [deletingId, setDeletingId] = useState<string | null>(null)
  // Import depuis les TOC de la section « Import par URL ».
  const [importing, setImporting] = useState(false)
  const [notice, setNotice] = useState('')
  // Refus d'une décision : gardé ici, pour rester lisible si la proposition a disparu.
  const [failure, setFailure] = useState<unknown>(null)
  const skills = catalog.data?.skills ?? []
  const proposals = catalog.data?.proposals ?? []
  const opened = skills.find((s) => s.id === openId)
  const deleting = skills.find((s) => s.id === deletingId)
  const reviewing = proposals.find((p) => p.id === reviewId)
  const close = () => {
    setCreating(false)
    setOpenId(null)
    setReviewId(null)
    setDeletingId(null)
    setImporting(false)
  }
  const { guard, dialog: guardDialog } = useSwitchGuard()
  const open = (action: () => void) =>
    guard([FORM_ID], () => {
      close()
      setNotice('')
      setFailure(null)
      action()
    })
  const done = async (text: string) => {
    close()
    setFailure(null)
    setNotice(text)
    await queryClient.invalidateQueries({ queryKey: QUERY_KEY })
  }
  // Décision refusée (proposition modifiée ou retirée par son auteur, nom déjà pris…) :
  // la liste est relue, l'administrateur décide sur ce qu'il lit maintenant.
  const failed = async (error: unknown) => {
    setFailure(error)
    await queryClient.invalidateQueries({ queryKey: QUERY_KEY })
  }
  const title = t('companionSkillsTitle')
  const waiting = t('companionSkillsProposalsTitle')
  return (
    <section className="panel stack" aria-label={title}>
      {guardDialog}
      <div className="panel-head">
        <h2 className="carto-detail-title">{title}</h2>
        {!readOnly && catalog.data ? (
          <div className="actions">
            {importing ? null : (
              <button type="button" className="btn" onClick={() => open(() => setImporting(true))}>
                {t('companionImportButton')}
              </button>
            )}
            <CreateButton open={creating || opened !== undefined} onOpen={() => open(() => setCreating(true))}>
              {t('companionSkillNew')}
            </CreateButton>
          </div>
        ) : null}
      </div>
      <p className="muted small">{t('companionSkillsIntro')}</p>
      <ErrorList messages={catalog.error ? errorMessages(t, catalog.error) : []} />
      <ErrorList messages={failure ? errorMessages(t, failure) : []} />
      {notice ? (
        <p role="status" className="info-note">
          {notice}
        </p>
      ) : null}
      {proposals.length > 0 ? (
        <div className="stack-tight" role="group" aria-label={waiting}>
          <h3 className="panel-title">{waiting}</h3>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>{t('companionSkillName')}</th>
                  <th>{t('companionSkillColAuthor')}</th>
                  <th>{t('colActions')}</th>
                </tr>
              </thead>
              <tbody>
                {proposals.map((proposal) => (
                  <tr key={proposal.id}>
                    <td>
                      <strong className="mono">{proposal.name}</strong> <ValidationBadge status="pending" />
                      <div className="muted small">{proposal.description}</div>
                    </td>
                    <td>{proposal.author || t('companionSkillAuthorUnknown')}</td>
                    <td>
                      <div className="actions">
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => open(() => setReviewId(proposal.id))}
                        >
                          {t('companionSkillReview')}
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}
      {importing ? (
        <CompanionImportPanel
          kind="skills"
          create={(c) =>
            api.createCompanionSkill({ name: c.name, description: c.description, instructions: c.instructions })
          }
          onDone={async (created, failed) => {
            if (failed === 0) setImporting(false)
            setNotice(created > 0 ? t('companionImportSkillsDone', { count: created }) : '')
            await queryClient.invalidateQueries({ queryKey: QUERY_KEY })
          }}
          onCancel={close}
        />
      ) : null}
      {catalog.data && reviewing ? (
        <ReviewPanel
          key={reviewing.id}
          proposal={reviewing}
          limits={catalog.data.limits}
          readOnly={readOnly}
          onDecided={done}
          onFailed={failed}
          onCancel={close}
        />
      ) : null}
      {catalog.data && (creating || opened) ? (
        <SkillForm
          key={opened?.id ?? 'new'}
          skill={opened}
          limits={catalog.data.limits}
          readOnly={readOnly}
          onSaved={done}
          onCancel={() => guard([FORM_ID], close)}
        />
      ) : null}
      {deleting ? <DeleteSkillDialog key={deleting.id} skill={deleting} onDeleted={done} onCancel={close} /> : null}
      {skills.length > 0 ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('companionSkillName')}</th>
                <th>{t('companionSkillColUsers')}</th>
                <th>{t('colActions')}</th>
              </tr>
            </thead>
            <tbody>
              {skills.map((skill) => (
                <tr key={skill.id}>
                  <td>
                    <strong className="mono">{skill.name}</strong>
                    <div className="muted small">{skill.description}</div>
                    {skill.author ? (
                      <div className="muted small">{t('companionSkillProposedBy', { author: skill.author })}</div>
                    ) : null}
                  </td>
                  <td>
                    {skill.users === 0 ? t('companionSkillNoUser') : t('companionSkillUsers', { count: skill.users })}
                  </td>
                  <td>
                    <div className="actions">
                      <button type="button" className="btn btn-sm" onClick={() => open(() => setOpenId(skill.id))}>
                        {readOnly ? t('companionSkillView') : t('companionSkillEdit')}
                      </button>
                      {!readOnly ? (
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          onClick={() => open(() => setDeletingId(skill.id))}
                        >
                          {t('companionSkillDelete')}
                        </button>
                      ) : null}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : catalog.data ? (
        <div className="empty-note">{t('companionSkillsEmpty')}</div>
      ) : null}
    </section>
  )
}

/** Une proposition, lue par l'administrateur : il la valide ou la refuse, sans la réécrire. */
function ReviewPanel({
  proposal,
  limits,
  readOnly,
  onDecided,
  onFailed,
  onCancel,
}: {
  proposal: CompanionSkill
  limits: CompanionSkillsAdmin['limits']
  readOnly: boolean
  onDecided: (notice: string) => void
  onFailed: (error: unknown) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const [refusing, setRefusing] = useState(false)
  const [reason, setReason] = useState('')
  const decide = useMutation({
    // La révision lue : si l'auteur a modifié sa proposition depuis, la décision est
    // refusée et le texte du moment est relu.
    mutationFn: (accepted: boolean) =>
      api.decideCompanionSkill(proposal.id, { accepted, revision: proposal.revision, reason: accepted ? '' : reason }),
    onSuccess: (decided) =>
      onDecided(
        t(decided.status === 'public' ? 'companionSkillValidated' : 'companionSkillRefused', { name: proposal.name }),
      ),
    onError: onFailed,
  })
  const title = t('companionSkillReviewTitle', { name: proposal.name })
  return (
    <section className="panel panel-form panel-form-wide stack" role="region" aria-label={title}>
      <div className="panel-head">
        <h3 className="panel-title">{title}</h3>
        <button type="button" className="btn btn-sm" onClick={onCancel}>
          {t('close')}
        </button>
      </div>
      <p className="muted small">
        {t('companionSkillProposedBy', { author: proposal.author || t('companionSkillAuthorUnknown') })}
      </p>
      <div className="field">
        <label className="field-label" htmlFor="companion-skill-review-name">
          {t('companionSkillName')}
        </label>
        <input id="companion-skill-review-name" className="input mono input-locked" value={proposal.name} readOnly />
      </div>
      <div className="field">
        <label className="field-label" htmlFor="companion-skill-review-description">
          {t('companionSkillDescription')}
        </label>
        {/* Une zone de texte : la description se lit en entier, même longue. */}
        <textarea
          id="companion-skill-review-description"
          className="textarea input-locked"
          rows={3}
          readOnly
          value={proposal.description}
        />
      </div>
      <div className="field">
        <label className="field-label" htmlFor="companion-skill-review-instructions">
          {t('companionSkillInstructions')}
        </label>
        <textarea
          id="companion-skill-review-instructions"
          className="textarea mono input-locked"
          rows={Math.min(20, Math.max(4, proposal.instructions.split('\n').length + 1))}
          // Lecture seule : le texte reste sélectionnable et défilable.
          readOnly
          value={proposal.instructions}
        />
        <span className="field-hint">{t('companionSkillReviewHint')}</span>
      </div>
      {readOnly ? null : refusing ? (
        <div className="stack-tight">
          <div className="field">
            <label className="field-label" htmlFor="companion-skill-refusal-reason">
              {t('companionSkillRefusalReason')}
            </label>
            <input
              id="companion-skill-refusal-reason"
              className="input"
              autoComplete="off"
              autoFocus
              maxLength={limits.reason}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
            <span className="field-hint">{t('companionSkillRefusalReasonHint')}</span>
          </div>
          <div className="actions">
            <BusyButton
              type="button"
              className="btn btn-danger"
              busy={decide.isPending}
              busyText={t('companionSkillDecideBusy')}
              onClick={() => decide.mutate(false)}
            >
              {t('companionSkillRefuseConfirm')}
            </BusyButton>
            <button type="button" className="btn" onClick={() => setRefusing(false)}>
              {t('cancel')}
            </button>
          </div>
        </div>
      ) : (
        <div className="actions">
          <BusyButton
            type="button"
            className="btn btn-primary"
            busy={decide.isPending}
            busyText={t('companionSkillDecideBusy')}
            onClick={() => decide.mutate(true)}
          >
            {t('companionSkillValidate')}
          </BusyButton>
          <button type="button" className="btn btn-danger" disabled={decide.isPending} onClick={() => setRefusing(true)}>
            {t('companionSkillRefuse')}
          </button>
        </div>
      )}
    </section>
  )
}

/** Création, modification ou (en lecture seule) consultation d'une skill publique. */
function SkillForm({
  skill,
  limits,
  readOnly,
  onSaved,
  onCancel,
}: {
  skill?: CompanionSkill
  limits: CompanionSkillsAdmin['limits']
  readOnly: boolean
  onSaved: (notice: string) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const [name, setName] = useState(skill?.name ?? '')
  const [description, setDescription] = useState(skill?.description ?? '')
  const [instructions, setInstructions] = useState(skill?.instructions ?? '')
  const save = useMutation({
    mutationFn: () => {
      const body = { name, description, instructions }
      return skill ? api.updateCompanionSkill(skill.id, body) : api.createCompanionSkill(body)
    },
    onSuccess: (saved) => onSaved(t(skill ? 'companionSkillSaved' : 'companionSkillCreated', { name: saved.name })),
  })
  const title = readOnly
    ? t('companionSkillViewTitle', { name })
    : skill
      ? t('companionSkillEditTitle')
      : t('companionSkillCreateTitle')
  // Modifié : une valeur diffère de celle de l'ouverture (la skill, ou un formulaire vide).
  const dirty =
    name !== (skill?.name ?? '') || description !== (skill?.description ?? '') || instructions !== (skill?.instructions ?? '')
  useUnsaved(FORM_ID, { label: title, dirty: !readOnly && dirty, saveable: true, saving: save.isPending }, () =>
    save.mutateAsync(),
  )
  return (
    // Panneau de saisie de la page, élargi : les instructions sont un texte long.
    <section className="panel panel-form panel-form-wide stack" role="region" aria-label={title}>
      <div className="panel-head">
        <h3 className="panel-title">{title}</h3>
        <button type="button" className="btn btn-sm" onClick={onCancel}>
          {readOnly ? t('close') : t('cancel')}
        </button>
      </div>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault()
          if (!readOnly) save.mutate()
        }}
      >
        <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
        <div className="field">
          <label className="field-label" htmlFor="companion-skill-name">
            {t('companionSkillName')}
          </label>
          <input
            id="companion-skill-name"
            className="input mono"
            autoComplete="off"
            spellCheck={false}
            maxLength={limits.name}
            value={name}
            disabled={readOnly}
            onChange={(e) => setName(e.target.value)}
          />
          <span className="field-hint">{t('companionSkillNameHint')}</span>
        </div>
        <div className="field">
          <label className="field-label" htmlFor="companion-skill-description">
            {t('companionSkillDescription')}
          </label>
          <input
            id="companion-skill-description"
            className="input"
            autoComplete="off"
            maxLength={limits.description}
            value={description}
            disabled={readOnly}
            onChange={(e) => setDescription(e.target.value)}
          />
          <span className="field-hint">{t('companionSkillDescriptionHint')}</span>
        </div>
        <div className="field">
          <label className="field-label" htmlFor="companion-skill-instructions">
            {t('companionSkillInstructions')}
          </label>
          <textarea
            id="companion-skill-instructions"
            className="textarea mono"
            rows={14}
            spellCheck
            maxLength={limits.instructions}
            value={instructions}
            // En lecture seule le texte reste sélectionnable et défilable.
            readOnly={readOnly}
            onChange={(e) => setInstructions(e.target.value)}
          />
          <span className="field-hint">
            {t('companionSkillInstructionsHint')}{' '}
            {t('companionSkillCount', { count: instructions.length, max: limits.instructions })}
          </span>
        </div>
        {!readOnly ? (
          <div className="actions">
            <BusyButton
              type="submit"
              className="btn btn-primary"
              busy={save.isPending}
              busyText={t('companionSkillSaveBusy')}
            >
              {skill ? t('companionSkillSave') : t('companionSkillCreate')}
            </BusyButton>
          </div>
        ) : null}
      </form>
    </section>
  )
}

/** Confirmation d'un retrait : dit combien d'utilisateurs ont coché la skill. */
function DeleteSkillDialog({
  skill,
  onDeleted,
  onCancel,
}: {
  skill: CompanionSkill
  onDeleted: (notice: string) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  // Relu à l'ouverture, sans cache : le nombre d'utilisateurs qui ont coché cette skill
  // maintenant, pas celui de la liste affichée depuis un moment.
  const fresh = useQuery({
    queryKey: ['companion-skill-usage', skill.id],
    queryFn: () => api.getCompanionSkill(skill.id),
    staleTime: 0,
    gcTime: 0,
  })
  const remove = useMutation({
    mutationFn: () => api.deleteCompanionSkill(skill.id),
    onSuccess: ({ users }) =>
      onDeleted(
        users > 0
          ? t('companionSkillDeletedUsers', { name: skill.name, count: users })
          : t('companionSkillDeleted', { name: skill.name }),
      ),
  })
  const users = fresh.data?.users
  const failure = remove.error ?? fresh.error
  return (
    <div className="panel stack" role="alertdialog" aria-label={t('companionSkillDeleteTitle')}>
      <ErrorList messages={failure ? errorMessages(t, failure) : []} />
      <p>{t('companionSkillDeleteConfirmText', { name: skill.name })}</p>
      {fresh.error ? null : (
        <p>
          {users === undefined
            ? t('loading')
            : users === 0
              ? t('companionSkillDeleteNoUser')
              : t('companionSkillDeleteUsers', { count: users })}
        </p>
      )}
      <div className="row">
        <BusyButton
          type="button"
          className="btn btn-danger"
          busy={remove.isPending}
          busyText={t('companionSkillDeleteBusy')}
          // Pas de retrait avant d'avoir lu (et montré) le nombre d'utilisateurs.
          disabled={users === undefined}
          onClick={() => remove.mutate()}
        >
          {t('companionSkillDeleteConfirm')}
        </BusyButton>
        <button type="button" className="btn" onClick={onCancel}>
          {t('cancel')}
        </button>
      </div>
    </div>
  )
}
