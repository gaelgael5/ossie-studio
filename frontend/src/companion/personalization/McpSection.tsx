import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { companionMcpApi } from '../../apiClient'
import type { CompanionMcpEntry, CompanionMcpProposal, MyCompanionMcp } from '../../apiClient'
import { errorMessages } from '../../errors'
import { isComposing } from '../../keyboard'
import { BusyButton } from '../../components/BusyButton'
import { ErrorList } from '../../components/ErrorList'
import { MY_MCP_KEY, McpAccess, McpAccessBadge, accessInTrouble } from '../McpAccess'
import { McpOAuthReturn } from '../McpOAuthReturn'
import { ValidationBadge } from '../ValidationBadge'
import { useUnsaved } from '../../referentiels/unsaved'

// Section « MCP supplémentaires » de la personnalisation (epic « Compagnons — lot 2 »,
// ticket e1c4c9ae ; Gael : « L'utilisateur pose son lien mais si l'admin ne valide pas ça
// ne passe pas. Il faut une vignette en attente de validation de l'admin. »).
//
// Trois choses : le catalogue validé par l'administrateur, où j'active un MCP et y
// branche mon accès ; mes propositions, avec leur vignette (en attente, ou refusée avec
// le motif) ; et de quoi proposer une URL. Une proposition n'est utilisable par
// personne tant qu'elle n'est pas validée — pas même par moi.
//
// Contrairement aux deux autres sections, celle-ci ne passe pas par le brouillon de la
// page ni par son bouton « Enregistrer » : chaque geste est appliqué tout de suite, par
// ses propres routes, et vaut pour la prochaine session du compagnon. Elle vit dans le
// formulaire de la page : elle n'a donc que des boutons, et la touche Entrée y est
// reprise pour ne pas envoyer ce formulaire. Elle ne lit rien du brouillon : elle ne
// prend donc aucune des propriétés d'une section (`SectionProps`).

export function McpSection() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const mine = useQuery({ queryKey: MY_MCP_KEY, queryFn: companionMcpApi.mine })
  const changed = (next: MyCompanionMcp) => queryClient.setQueryData(MY_MCP_KEY, next)
  const title = t('companionMcpTitle')
  const data = mine.data
  const catalog = data?.catalog ?? []
  const proposals = data?.proposals ?? []
  return (
    <section className="page-section stack" aria-label={title}>
      <div className="section-head">
        <h2 className="section-title">{title}</h2>
      </div>
      <p className="muted small">{t('companionMcpIntro')}</p>
      {/* Retour de « Se connecter » : réussi, ou refusé avec sa raison. */}
      <McpOAuthReturn labelOf={(id) => catalog.find((entry) => entry.id === id)?.label} />
      <ErrorList messages={mine.error ? errorMessages(t, mine.error) : []} />
      {data ? (
        <>
          {catalog.length > 0 ? (
            catalog.map((entry) => <Entry key={entry.id} entry={entry} data={data} onChanged={changed} />)
          ) : (
            <div className="empty-note">{t('companionMcpCatalogEmpty')}</div>
          )}
          {proposals.length > 0 ? (
            <div className="panel stack" role="group" aria-label={t('companionMcpProposals')}>
              <h3 className="panel-title">{t('companionMcpProposals')}</h3>
              <ul className="stack-tight">
                {proposals.map((proposal) => (
                  <Proposal key={proposal.id} proposal={proposal} onChanged={changed} />
                ))}
              </ul>
            </div>
          ) : null}
          <ProposeForm data={data} onChanged={changed} />
        </>
      ) : mine.isLoading ? (
        <p className="muted">{t('loading')}</p>
      ) : null}
    </section>
  )
}

/** Une entrée du catalogue : l'activer, y brancher mon accès. */
function Entry({
  entry,
  data,
  onChanged,
}: {
  entry: CompanionMcpEntry
  data: MyCompanionMcp
  onChanged: (next: MyCompanionMcp) => void
}) {
  const { t } = useTranslation()
  const toggle = useMutation({
    mutationFn: (enabled: boolean) => companionMcpApi.setEnabled(entry.id, enabled),
    onSuccess: onChanged,
  })
  const tools = entry.tools ?? []
  // Ticket 21ea221f : l'administrateur peut fournir un accès global (pour tout le monde,
  // sans démarche) et/ou laisser chacun brancher le sien. L'interrupteur est le même :
  // décoché, ce MCP est éteint pour moi seul, quel que soit l'accès.
  const individual = entry.individual !== false
  const global = entry.global ?? null
  const names = (list: { name: string }[]) => list.map((tool) => tool.name).join(', ')
  return (
    <div className="panel stack" role="group" aria-label={entry.label}>
      <div className="panel-head">
        <h3 className="panel-title">{entry.label}</h3>
        {individual ? <McpAccessBadge state={entry.access.state} /> : null}
      </div>
      <p className="muted small mono">{entry.url}</p>
      {global ? (
        <p className="small">
          {global.tools.length > 0
            ? t('companionMcpGlobalTools', { count: global.tools.length, names: names(global.tools) })
            : t('companionMcpNoTool')}
        </p>
      ) : null}
      {individual ? (
        <p className="small">
          {tools.length > 0
            ? t(global ? 'companionMcpIndividualTools' : 'companionMcpTools', {
                count: tools.length,
                names: names(tools),
              })
            : t('companionMcpNoTool')}
        </p>
      ) : null}
      <ErrorList messages={toggle.error ? errorMessages(t, toggle.error) : []} />
      <label className="check">
        <input
          type="checkbox"
          checked={entry.enabled}
          disabled={toggle.isPending}
          onChange={(e) => toggle.mutate(e.target.checked)}
        />
        <span>{t('companionMcpEnable')}</span>
      </label>
      {global ? <span className="field-hint">{t('companionMcpGlobalHint')}</span> : null}
      {entry.enabled && global && global.state === 'unavailable' && entry.uses === 'global' ? (
        <p role="alert" className="text-danger small">
          {t('companionMcpGlobalUnavailable')}
        </p>
      ) : null}
      {entry.enabled && individual && !global && accessInTrouble(entry.access.state) ? (
        <p role="alert" className="text-danger small">
          {t('companionMcpIgnored')}
        </p>
      ) : null}
      {individual ? (
        <>
          {global ? <p className="muted small">{t('companionMcpIndividualReplacesGlobal')}</p> : null}
          <McpAccess entry={entry} data={data} onChanged={onChanged} />
        </>
      ) : null}
    </div>
  )
}

/** Une de mes propositions : sa vignette, le motif d'un refus, et de quoi la retirer. */
function Proposal({
  proposal,
  onChanged,
}: {
  proposal: CompanionMcpProposal
  onChanged: (next: MyCompanionMcp) => void
}) {
  const { t } = useTranslation()
  const withdraw = useMutation({
    mutationFn: () => companionMcpApi.withdraw(proposal.id),
    onSuccess: onChanged,
  })
  return (
    <li className="stack-tight">
      <div className="row">
        <strong>{proposal.label}</strong> <ValidationBadge status={proposal.status} />
        <BusyButton
          type="button"
          className="btn btn-sm"
          busy={withdraw.isPending}
          busyText={t('companionMcpBusy')}
          onClick={() => withdraw.mutate()}
          aria-label={t('companionMcpWithdrawLabel', { label: proposal.label })}
        >
          {t('companionMcpWithdraw')}
        </BusyButton>
      </div>
      <span className="muted small mono">{proposal.url}</span>
      <span className="small">
        {proposal.status === 'refused'
          ? t('companionMcpRefusedReason', { reason: proposal.refusal_reason })
          : t('companionMcpPendingHint')}
      </span>
      <ErrorList messages={withdraw.error ? errorMessages(t, withdraw.error) : []} />
    </li>
  )
}

/** Proposer un MCP : un libellé et une URL en HTTPS, rien d'autre. */
function ProposeForm({ data, onChanged }: { data: MyCompanionMcp; onChanged: (next: MyCompanionMcp) => void }) {
  const { t } = useTranslation()
  const [label, setLabel] = useState('')
  const [url, setUrl] = useState('')
  const [sent, setSent] = useState('')
  const propose = useMutation({
    mutationFn: () => companionMcpApi.propose({ label, url }),
    onSuccess: (next) => {
      setSent(label.trim())
      setLabel('')
      setUrl('')
      onChanged(next)
    },
  })
  const ready = label.trim() !== '' && url.trim() !== ''
  const send = () => {
    if (!ready || propose.isPending) return
    setSent('')
    propose.mutate()
  }
  const onEnter = (e: React.KeyboardEvent<HTMLInputElement>) => {
    // Entrée propose le MCP, sans envoyer le formulaire de la page ; pas pendant une
    // composition, où elle valide les caractères (61153ea5).
    if (e.key !== 'Enter' || isComposing(e)) return
    e.preventDefault()
    send()
  }
  const title = t('companionMcpProposeTitle')
  // Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : une proposition
  // commencée et non envoyée pose la question à la sortie de la page.
  useUnsaved(
    'companion-mcp-proposal',
    { label: title, dirty: label !== '' || url !== '', saveable: ready, saving: propose.isPending },
    () => {
      setSent('')
      return propose.mutateAsync()
    },
  )
  return (
    <div className="panel stack" role="group" aria-label={title}>
      <h3 className="panel-title">{title}</h3>
      <p className="muted small">{t('companionMcpProposeIntro')}</p>
      <ErrorList messages={propose.error ? errorMessages(t, propose.error) : []} />
      {sent ? (
        <p role="status" className="info-note">
          {t('companionMcpProposed', { label: sent })}
        </p>
      ) : null}
      <div className="field">
        <label className="field-label" htmlFor="companion-mcp-label">
          {t('companionMcpLabel')}
        </label>
        <input
          id="companion-mcp-label"
          className="input"
          autoComplete="off"
          maxLength={data.limits?.label}
          value={label}
          onChange={(e) => setLabel(e.target.value)}
          onKeyDown={onEnter}
        />
      </div>
      <div className="field">
        <label className="field-label" htmlFor="companion-mcp-url">
          {t('companionMcpUrl')}
        </label>
        <input
          id="companion-mcp-url"
          className="input mono"
          type="url"
          inputMode="url"
          autoComplete="off"
          placeholder="https://"
          maxLength={data.limits?.url}
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          onKeyDown={onEnter}
        />
        <span className="field-hint">{t('companionMcpUrlHint')}</span>
      </div>
      <div className="row">
        <BusyButton
          type="button"
          className="btn"
          busy={propose.isPending}
          busyText={t('companionMcpProposeBusy')}
          disabled={!ready}
          onClick={send}
        >
          {t('companionMcpPropose')}
        </BusyButton>
      </div>
    </div>
  )
}
