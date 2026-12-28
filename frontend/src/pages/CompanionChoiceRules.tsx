import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { api } from '../apiClient'
import { globalCapabilities } from '../spaceCapabilities'
import type { CompanionChoiceRule, CompanionChoiceRuleInput, CompanionChoiceRulesAdmin } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { CreateButton } from '../components/CreatePanel'
import { ErrorList } from '../components/ErrorList'
import { useSession } from '../hooks'
import { sameFormValue } from '../formEdits'
import { useSwitchGuard, useUnsaved } from '../referentiels/unsaved'

// Règles de choix du moteur (epic « Compagnons — lot 3 », ticket ecde63ad ; Gael : « soit
// l'utilisateur laisse la liste des connexions ouverte […] soit l'admin a choisi pour tout
// le monde et verrouille des fournisseurs et des modèles. il peut même en imposer suivant
// les rôles. »). Une règle pour tout le monde, au plus une par rôle d'agent. L'écran ne fait
// qu'écrire les règles : le serveur les applique, et refuse tout choix qu'elles ne
// permettent pas. Lecture : companions:read ; le reste : companions:write.

const QUERY_KEY = ['companion-choice-rules']
// Le formulaire ouvert déclare sa saisie à la garde de sortie (ticket 2 de l'epic « Ne jamais
// perdre une saisie ») ; le fermer ou ouvrir autre chose à sa place pose la question.
const FORM_ID = 'companion-rule-form'

type Mode = 'off' | 'all' | 'some'
type Pick = { mode: Mode; models: string[]; typed: string }
type Draft = { roleId: string; copilot: boolean; picks: Record<string, Pick> }

function ruleTarget(t: TFunction, rule: CompanionChoiceRule): string {
  return rule.role_label ?? t('companionRuleEveryone')
}

/** Ce que la règle permet, en une ligne : Copilot, puis chaque connexion et ses modèles. */
function ruleSummary(t: TFunction, rule: CompanionChoiceRule): string {
  const parts = [
    ...(rule.copilot ? ['GitHub Copilot'] : []),
    ...rule.connections.map((c) => `${c.label} (${c.models ? c.models.join(', ') : t('companionRuleAllModels')})`),
  ]
  return parts.length > 0 ? parts.join(' · ') : t('companionRuleNothing')
}

export function CompanionChoiceRules() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const readOnly = !globalCapabilities(useSession().data).includes('companions:write')
  const data = useQuery({ queryKey: QUERY_KEY, queryFn: api.getCompanionChoiceRules })
  const [editing, setEditing] = useState<CompanionChoiceRule | 'new' | null>(null)
  const [deleting, setDeleting] = useState<CompanionChoiceRule | null>(null)
  const [notice, setNotice] = useState('')
  const rules = data.data?.rules ?? []
  const done = (text: string) => {
    setEditing(null)
    setDeleting(null)
    setNotice(text)
    // Les connexions affichent les règles qui les citent (confirmation de suppression).
    void queryClient.invalidateQueries({ queryKey: ['companion-connections'] })
  }
  const { guard, dialog: guardDialog } = useSwitchGuard()
  const leaving = (go: () => void) => guard([FORM_ID], go)
  const title = t('companionRulesTitle')
  return (
    <section className="panel stack" aria-label={title}>
      {guardDialog}
      <div className="panel-head">
        <h2 className="carto-detail-title">{title}</h2>
        {!readOnly && data.data ? (
          <CreateButton open={editing !== null} onOpen={() => (setNotice(''), setDeleting(null), setEditing('new'))}>
            {t('companionRuleNew')}
          </CreateButton>
        ) : null}
      </div>
      <p className="muted small">{t('companionRulesIntro')}</p>
      {/* Décision 8, assumée par Gael : la personne choisit son rôle, donc sa règle. */}
      <p className="info-note small">{t('companionRulesLockWarning')}</p>
      <ErrorList messages={data.error ? errorMessages(t, data.error) : []} />
      {notice ? <p role="status" className="info-note">{notice}</p> : null}
      {data.data && editing ? (
        <RuleForm
          key={editing === 'new' ? 'new' : editing.id}
          rule={editing === 'new' ? undefined : editing}
          admin={data.data}
          readOnly={readOnly}
          onSaved={(next, label) => {
            queryClient.setQueryData(QUERY_KEY, next)
            done(t('companionRuleSaved', { target: label }))
          }}
          onCancel={() => leaving(() => setEditing(null))}
        />
      ) : null}
      {deleting ? (
        <DeleteRuleDialog
          rule={deleting}
          onDeleted={async () => {
            done(t('companionRuleDeleted', { target: ruleTarget(t, deleting) }))
            await queryClient.invalidateQueries({ queryKey: QUERY_KEY })
          }}
          onCancel={() => setDeleting(null)}
        />
      ) : null}
      {rules.length > 0 ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('companionRuleTarget')}</th>
                <th>{t('companionRulePermitted')}</th>
                <th>{t('colActions')}</th>
              </tr>
            </thead>
            <tbody>
              {rules.map((rule) => (
                <tr key={rule.id}>
                  <td>
                    <strong>{ruleTarget(t, rule)}</strong>
                  </td>
                  <td>{ruleSummary(t, rule)}</td>
                  <td>
                    <div className="actions">
                      <button type="button" className="btn btn-sm" onClick={() => leaving(() => (setNotice(''), setDeleting(null), setEditing(rule)))}>
                        {readOnly ? t('companionRuleView') : t('companionRuleEdit')}
                      </button>
                      {!readOnly ? (
                        <button type="button" className="btn btn-sm btn-danger" onClick={() => leaving(() => (setNotice(''), setEditing(null), setDeleting(rule)))}>
                          {t('companionRuleDelete')}
                        </button>
                      ) : null}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : data.data ? (
        <div className="empty-note">{t('companionRulesEmpty')}</div>
      ) : null}
    </section>
  )
}

function draftOf(rule: CompanionChoiceRule | undefined, admin: CompanionChoiceRulesAdmin): Draft {
  const picks: Record<string, Pick> = {}
  for (const c of admin.connections) {
    const cited = rule?.connections.find((x) => x.connection_id === c.id)
    const models = cited?.models ?? []
    picks[c.id] = {
      mode: !cited ? 'off' : cited.models ? 'some' : 'all',
      models: models.filter((m) => c.models.includes(m)),
      // Les noms hors de la liste autorisée : saisis pour les clés personnelles (décision 7).
      typed: models.filter((m) => !c.models.includes(m)).join(', '),
    }
  }
  const taken = new Set(admin.rules.map((r) => r.role_id ?? ''))
  const firstFree = ['', ...admin.roles.map((r) => r.id)].find((id) => !taken.has(id)) ?? ''
  return { roleId: rule ? (rule.role_id ?? '') : firstFree, copilot: rule?.copilot ?? false, picks }
}

/** Deux brouillons qui disent la même chose (l'ordre des modèles cochés ne compte pas). */
function sameDraft(a: Draft, b: Draft): boolean {
  const norm = (d: Draft) => ({
    ...d,
    picks: Object.fromEntries(Object.entries(d.picks).map(([id, p]) => [id, { ...p, models: [...p.models].sort() }])),
  })
  return sameFormValue(norm(a), norm(b))
}

function inputOf(draft: Draft): CompanionChoiceRuleInput {
  const connections = Object.entries(draft.picks)
    .filter(([, p]) => p.mode !== 'off')
    .map(([id, p]) => {
      if (p.mode === 'all') return { connection_id: id, models: null }
      const typed = p.typed.split(',').map((m) => m.trim()).filter(Boolean)
      // Une sélection vide part telle quelle : le serveur la refuse (jamais lue comme « tous »).
      return { connection_id: id, models: [...new Set([...p.models, ...typed])] }
    })
  return { role_id: draft.roleId || null, copilot: draft.copilot, connections }
}

/** Création, modification ou (en lecture seule) consultation d'une règle. */
function RuleForm({
  rule,
  admin,
  readOnly,
  onSaved,
  onCancel,
}: {
  rule?: CompanionChoiceRule
  admin: CompanionChoiceRulesAdmin
  readOnly: boolean
  onSaved: (next: CompanionChoiceRulesAdmin, target: string) => void
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const [opening] = useState<Draft>(() => draftOf(rule, admin))
  const [draft, setDraft] = useState<Draft>(opening)
  const taken = new Set(admin.rules.filter((r) => r.id !== rule?.id).map((r) => r.role_id ?? ''))
  const targets = [{ id: '', label: t('companionRuleEveryone') }, ...admin.roles].filter((r) => !taken.has(r.id))
  const target = targets.find((r) => r.id === draft.roleId)?.label ?? ''
  const save = useMutation({
    mutationFn: () => api.saveCompanionChoiceRule(inputOf(draft)),
    onSuccess: (next) => onSaved(next, target),
  })
  const setPick = (id: string, patch: Partial<Pick>) =>
    setDraft((d) => ({ ...d, picks: { ...d.picks, [id]: { ...d.picks[id]!, ...patch } } }))
  const title = rule ? t('companionRuleEditTitle', { target: ruleTarget(t, rule) }) : t('companionRuleCreateTitle')
  // Modifié : le brouillon diffère de celui de l'ouverture.
  useUnsaved(
    FORM_ID,
    { label: title, dirty: !readOnly && !sameDraft(draft, opening), saveable: true, saving: save.isPending },
    () => save.mutateAsync(),
  )
  return (
    <form
      className="panel panel-form stack"
      aria-label={title}
      onSubmit={(e) => {
        e.preventDefault()
        if (!readOnly) save.mutate()
      }}
    >
      <div className="panel-head">
        <h3 className="panel-title">{title}</h3>
        <button type="button" className="btn btn-sm" onClick={onCancel}>
          {readOnly ? t('close') : t('cancel')}
        </button>
      </div>
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      <div className="field">
        <label className="field-label" htmlFor="companion-rule-target">
          {t('companionRuleTarget')}
        </label>
        {/* Le périmètre d'une règle existante ne change pas : on en crée une autre. */}
        <select
          id="companion-rule-target"
          className="select"
          value={draft.roleId}
          disabled={readOnly || rule !== undefined}
          onChange={(e) => setDraft((d) => ({ ...d, roleId: e.target.value }))}
        >
          {targets.map((r) => (
            <option key={r.id} value={r.id}>
              {r.label}
            </option>
          ))}
        </select>
      </div>
      <label className="row">
        <input
          type="checkbox"
          checked={draft.copilot}
          disabled={readOnly}
          onChange={(e) => setDraft((d) => ({ ...d, copilot: e.target.checked }))}
        />
        {t('companionRuleCopilot')}
      </label>
      <span className="field-hint">{t('companionRuleCopilotHint')}</span>
      {admin.connections.map((c) => {
        const pick = draft.picks[c.id]!
        const selectId = `companion-rule-${c.id}`
        return (
          <div key={c.id} className="field">
            <label className="field-label" htmlFor={selectId}>
              {c.label}
            </label>
            <select id={selectId} className="select" value={pick.mode} disabled={readOnly} onChange={(e) => setPick(c.id, { mode: e.target.value as Mode })}>
              <option value="off">{t('companionRuleModeOff')}</option>
              <option value="all">{t('companionRuleModeAll')}</option>
              <option value="some">{t('companionRuleModeSome')}</option>
            </select>
            {pick.mode === 'some' ? (
              <div className="stack stack-tight">
                {c.models.map((m) => (
                  <label key={m} className="row">
                    <input
                      type="checkbox"
                      checked={pick.models.includes(m)}
                      disabled={readOnly}
                      onChange={(e) =>
                        setPick(c.id, { models: e.target.checked ? [...pick.models, m] : pick.models.filter((x) => x !== m) })
                      }
                    />
                    {m}
                  </label>
                ))}
                {/* Sans liste autorisée, ou avec des clés personnelles : des noms saisis (décision 7). */}
                {c.models.length === 0 || c.personal_keys ? (
                  <input
                    className="input"
                    aria-label={t('companionRuleTypedModels', { label: c.label })}
                    placeholder={t('companionRuleTypedHint')}
                    value={pick.typed}
                    disabled={readOnly}
                    onChange={(e) => setPick(c.id, { typed: e.target.value })}
                  />
                ) : null}
              </div>
            ) : null}
          </div>
        )
      })}
      {!readOnly ? (
        <div className="actions">
          <BusyButton type="submit" className="btn btn-primary" busy={save.isPending} busyText={t('companionRuleSaveBusy')}>
            {t('companionRuleSave')}
          </BusyButton>
        </div>
      ) : null}
    </form>
  )
}

function DeleteRuleDialog({ rule, onDeleted, onCancel }: { rule: CompanionChoiceRule; onDeleted: () => void; onCancel: () => void }) {
  const { t } = useTranslation()
  const remove = useMutation({ mutationFn: () => api.deleteCompanionChoiceRule(rule.id), onSuccess: onDeleted })
  return (
    <div className="panel stack" role="alertdialog" aria-label={t('companionRuleDeleteTitle')}>
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
      <p>{t('companionRuleDeleteConfirmText', { target: ruleTarget(t, rule) })}</p>
      <div className="row">
        <BusyButton type="button" className="btn btn-danger" busy={remove.isPending} busyText={t('companionRuleDeleteBusy')} onClick={() => remove.mutate()}>
          {t('companionRuleDeleteTitle')}
        </BusyButton>
        <button type="button" className="btn" onClick={onCancel}>
          {t('cancel')}
        </button>
      </div>
    </div>
  )
}
