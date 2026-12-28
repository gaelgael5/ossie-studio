import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../../apiClient'
import type { CompanionPersonalization, CompanionSkillProposal, CompanionSkillProposals } from '../../apiClient'
import { errorMessages } from '../../errors'
import { BusyButton } from '../../components/BusyButton'
import { ErrorList } from '../../components/ErrorList'
import { ValidationBadge } from '../ValidationBadge'
import { UnsavedCloseDialog, useUnsaved } from '../../referentiels/unsaved'
import type { SectionProps } from './sections'

// Section « Skills » de la personnalisation (ticket e79a0079 ; Gael : « Il choisit parmi
// les publiques (il les coche), et peut faire des propositions à l'admin qui les
// valide. »).
//
// Deux choses, qui ne s'enregistrent pas de la même façon :
//  - les skills publiques cochées font partie du brouillon de la page : elles sont
//    enregistrées par « Enregistrer », avec le reste, et valent pour la prochaine session
//    du compagnon ;
//  - une proposition part tout de suite chez l'administrateur (ses propres appels) : elle
//    n'attend pas « Enregistrer », et personne ne peut la cocher tant qu'elle n'est pas
//    validée, pas même son auteur.
//
// Une skill ne porte que des instructions (un nom, une description, un texte) : elle ne
// donne aucun droit au compagnon.

/** Parmi ces skills, celles qui sont encore au catalogue : une skill retirée par un
 *  administrateur n'est plus cochée. */
export function publicSkillIds(data: CompanionPersonalization, ids: string[]): string[] {
  const known = new Set((data.skills ?? []).map((skill) => skill.id))
  return ids.filter((id) => known.has(id))
}

/** Les mêmes skills cochées, quel que soit l'ordre. */
export function sameSkillIds(a: string[], b: string[]): boolean {
  return a.length === b.length && a.every((id) => b.includes(id))
}

export function SkillsSection({ data, draft, onChange }: SectionProps) {
  const { t } = useTranslation()
  const title = t('companionSkillsMineTitle')
  const skills = data.skills ?? []
  const toggle = (id: string, checked: boolean) =>
    onChange({ skill_ids: checked ? [...draft.skill_ids, id] : draft.skill_ids.filter((other) => other !== id) })
  return (
    <section className="page-section stack" aria-label={title}>
      <div className="section-head">
        <h2 className="section-title">{title}</h2>
      </div>
      <p className="muted small">{t('companionSkillsMineIntro')}</p>
      {skills.length === 0 ? (
        <div className="empty-note">{t('companionSkillsMineEmpty')}</div>
      ) : (
        <div className="panel stack">
          <fieldset className="fieldset stack-tight">
            <legend className="field-label">{t('companionSkillsMineLegend')}</legend>
            {skills.map((skill) => (
              <label key={skill.id} className="check">
                <input
                  type="checkbox"
                  checked={draft.skill_ids.includes(skill.id)}
                  onChange={(e) => toggle(skill.id, e.target.checked)}
                />
                <span>
                  <span className="mono">{skill.name}</span>
                  <span className="muted small"> — {skill.description}</span>
                </span>
              </label>
            ))}
          </fieldset>
        </div>
      )}
      <SkillProposals />
    </section>
  )
}

// Clé « compan… » : le volet du compagnon ne la relit pas après une écriture (voir
// `refreshScreen` dans CompanionProvider).
const PROPOSALS_KEY = ['companion-skill-proposals']

/** « Mes propositions » : ce que j'ai proposé à l'administrateur, et où en est chacune. */
function SkillProposals() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const mine = useQuery({ queryKey: PROPOSALS_KEY, queryFn: api.getMyCompanionSkillProposals })
  const [creating, setCreating] = useState(false)
  const [openId, setOpenId] = useState<string | null>(null)
  const [withdrawingId, setWithdrawingId] = useState<string | null>(null)
  const [notice, setNotice] = useState('')
  const proposals = mine.data?.proposals ?? []
  const opened = proposals.find((p) => p.id === openId)
  const withdrawing = proposals.find((p) => p.id === withdrawingId)
  const close = () => {
    setCreating(false)
    setOpenId(null)
    setWithdrawingId(null)
  }
  const done = async (text: string) => {
    close()
    setNotice(text)
    await queryClient.invalidateQueries({ queryKey: PROPOSALS_KEY })
  }
  const open = (action: () => void) => {
    close()
    setNotice('')
    action()
  }
  const title = t('companionSkillProposalsTitle')
  return (
    <div className="panel stack" role="group" aria-label={title}>
      <div className="panel-head">
        <h3 className="panel-title">{title}</h3>
        <button type="button" className="btn btn-sm" onClick={() => open(() => setCreating(true))}>
          {t('companionSkillPropose')}
        </button>
      </div>
      <p className="muted small">{t('companionSkillProposalsIntro')}</p>
      <ErrorList messages={mine.error ? errorMessages(t, mine.error) : []} />
      {notice ? (
        <p role="status" className="info-note">
          {notice}
        </p>
      ) : null}
      {withdrawing ? (
        <WithdrawDialog key={withdrawing.id} proposal={withdrawing} onWithdrawn={done} onCancel={close} />
      ) : null}
      {proposals.length > 0 ? (
        <ul className="list-plain stack">
          {proposals.map((proposal) => (
            <li key={proposal.id} className="stack-tight">
              <div className="row">
                <strong className="mono">{proposal.name}</strong>
                {/* Une proposition validée ne porte pas de vignette : son état est dit en clair. */}
                <ValidationBadge status={proposal.status} />
              </div>
              <div className="muted small">{proposal.description}</div>
              {proposal.status === 'validated' ? (
                <div className="small">{t('companionSkillProposalValidated')}</div>
              ) : null}
              {proposal.status === 'refused' ? (
                <div className="small">
                  {proposal.refusal_reason
                    ? t('companionSkillProposalRefusedReason', { reason: proposal.refusal_reason })
                    : t('companionSkillProposalRefusedNoReason')}
                </div>
              ) : null}
              {proposal.status === 'validated' ? null : (
                <div className="actions">
                  <button type="button" className="btn btn-sm" onClick={() => open(() => setOpenId(proposal.id))}>
                    {proposal.status === 'refused' ? t('companionSkillProposalResume') : t('companionSkillProposalEdit')}
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm btn-danger"
                    onClick={() => open(() => setWithdrawingId(proposal.id))}
                  >
                    {t('companionSkillProposalWithdraw')}
                  </button>
                </div>
              )}
            </li>
          ))}
        </ul>
      ) : mine.data ? (
        <p className="muted">{t('companionSkillProposalsEmpty')}</p>
      ) : null}
      {creating || opened ? (
        <ProposalDialog
          key={opened?.id ?? 'new'}
          proposal={opened}
          limits={mine.data?.limits}
          onSaved={done}
          onCancel={close}
        />
      ) : null}
    </div>
  )
}

/** Écrire une skill et la proposer, ou reprendre une proposition (en attente ou refusée).
 *
 *  La page de personnalisation est un seul formulaire : cette fenêtre est rendue hors de
 *  lui (portail) et n'en est pas un — sa saisie ne déclenche jamais « Enregistrer ». */
function ProposalDialog({
  proposal,
  limits,
  onSaved,
  onCancel,
}: {
  proposal?: CompanionSkillProposal
  limits?: CompanionSkillProposals['limits']
  onSaved: (notice: string) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const [name, setName] = useState(proposal?.name ?? '')
  const [description, setDescription] = useState(proposal?.description ?? '')
  const [instructions, setInstructions] = useState(proposal?.instructions ?? '')
  const save = useMutation({
    mutationFn: () => {
      const body = { name, description, instructions }
      return proposal ? api.reproposeCompanionSkill(proposal.id, body) : api.proposeCompanionSkill(body)
    },
    onSuccess: (saved) => onSaved(t('companionSkillProposed', { name: saved.name })),
  })
  const title = proposal ? t('companionSkillProposalEditTitle') : t('companionSkillProposeTitle')
  // Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : quitter la page avec
  // une saisie en cours pose la question ; « Annuler » et Échap demandent d'abord.
  const dirty =
    name !== (proposal?.name ?? '') ||
    description !== (proposal?.description ?? '') ||
    instructions !== (proposal?.instructions ?? '')
  useUnsaved('companion-skill-proposal', { label: title, dirty, saveable: true, saving: save.isPending }, () =>
    save.mutateAsync(),
  )
  const [confirming, setConfirming] = useState(false)
  const requestClose = () => (dirty ? setConfirming(true) : onCancel())
  const latest = useRef({ requestClose, confirming })
  latest.current = { requestClose, confirming }
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        // Échap sur la confirmation : on reste.
        if (latest.current.confirming) setConfirming(false)
        else latest.current.requestClose()
      }
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [])
  return createPortal(
    <>
      <div className="modal-backdrop">
        <div role="dialog" aria-modal="true" aria-label={title} className="panel modal-panel stack">
          <div className="row modal-head">
            <h2>{title}</h2>
          </div>
          <p className="muted small">{t('companionSkillProposeIntro')}</p>
          {proposal?.status === 'refused' ? (
            <p className="info-note">
              {proposal.refusal_reason
                ? t('companionSkillProposalRefusedReason', { reason: proposal.refusal_reason })
                : t('companionSkillProposalRefusedNoReason')}
            </p>
          ) : null}
          <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
          <div className="field">
            <label className="field-label" htmlFor="companion-skill-proposal-name">
              {t('companionSkillName')}
            </label>
            <input
              id="companion-skill-proposal-name"
              className="input mono"
              autoComplete="off"
              autoFocus
              spellCheck={false}
              maxLength={limits?.name}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
            <span className="field-hint">{t('companionSkillNameHint')}</span>
          </div>
          <div className="field">
            <label className="field-label" htmlFor="companion-skill-proposal-description">
              {t('companionSkillDescription')}
            </label>
            <input
              id="companion-skill-proposal-description"
              className="input"
              autoComplete="off"
              maxLength={limits?.description}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
            <span className="field-hint">{t('companionSkillDescriptionHint')}</span>
          </div>
          <div className="field">
            <label className="field-label" htmlFor="companion-skill-proposal-instructions">
              {t('companionSkillInstructions')}
            </label>
            <textarea
              id="companion-skill-proposal-instructions"
              className="textarea mono"
              rows={12}
              spellCheck
              maxLength={limits?.instructions}
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
            />
            <span className="field-hint">
              {t('companionSkillInstructionsHint')}{' '}
              {limits ? t('companionSkillCount', { count: instructions.length, max: limits.instructions }) : null}
            </span>
          </div>
          <div className="row modal-foot">
            <button type="button" className="btn" onClick={requestClose}>
              {t('cancel')}
            </button>
            <BusyButton
              type="button"
              className="btn btn-primary"
              busy={save.isPending}
              busyText={t('companionSkillProposeBusy')}
              onClick={() => save.mutate()}
            >
              {proposal ? t('companionSkillProposeAgain') : t('companionSkillProposeConfirm')}
            </BusyButton>
          </div>
        </div>
      </div>
      {confirming ? (
        <UnsavedCloseDialog
          label={title}
          saving={save.isPending}
          onStay={() => setConfirming(false)}
          onDiscard={onCancel}
          onSave={() => {
            // Un échec garde la fenêtre ouverte, avec son message.
            setConfirming(false)
            save.mutate()
          }}
        />
      ) : null}
    </>,
    document.body,
  )
}

/** Confirmation du retrait d'une proposition. */
function WithdrawDialog({
  proposal,
  onWithdrawn,
  onCancel,
}: {
  proposal: CompanionSkillProposal
  onWithdrawn: (notice: string) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const remove = useMutation({
    mutationFn: () => api.withdrawCompanionSkillProposal(proposal.id),
    onSuccess: () => onWithdrawn(t('companionSkillProposalWithdrawn', { name: proposal.name })),
  })
  return (
    <div className="panel stack" role="alertdialog" aria-label={t('companionSkillProposalWithdrawTitle')}>
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
      <p>{t('companionSkillProposalWithdrawText', { name: proposal.name })}</p>
      <div className="row">
        <BusyButton
          type="button"
          className="btn btn-danger"
          busy={remove.isPending}
          busyText={t('companionSkillProposalWithdrawBusy')}
          onClick={() => remove.mutate()}
        >
          {t('companionSkillProposalWithdrawConfirm')}
        </BusyButton>
        <button type="button" className="btn" onClick={onCancel}>
          {t('cancel')}
        </button>
      </div>
    </div>
  )
}
