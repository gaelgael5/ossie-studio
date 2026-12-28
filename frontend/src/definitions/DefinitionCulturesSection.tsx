import { useMemo, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ManagedCultures } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { useWorkspace } from '../workspace'
import { LEXICON_CULTURES, cultureName } from './DefinitionCultures'
import { MANAGED_CULTURES_QUERY, useManagedCultures } from './managedCultures'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { useFormEdits } from '../formEdits'
import { EditsChangedElsewhere } from '../components/EditsChangedElsewhere'

// Section « Cultures » de la page Réglages (ticket 01e335eb). Gael, 15/12/2026 : « Dans
// les réglages ajoute une section pour selectionner les cultures que l'on veut gérer dans
// l'application. apres ca dans la liste n'affiche que ce qui est déclaré comme géré. le
// choix des cultures est à mettre dans le git. » Une case par culture ; la liste est écrite
// dans le brouillon de la personne (`definitions/_modele/cultures.yaml`), à côté du modèle
// des définitions, avec le même droit : `cartographie:write`. Sans lui, tout est en lecture
// seule.

export function DefinitionCulturesSection() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  if (!ws.spaceId || !ws.branchId) {
    return ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <div className="empty-note">{t('noSpaceYet')}</div>
  }
  return <CulturesScreen spaceId={ws.spaceId} branchId={ws.branchId} />
}

function CulturesScreen({ spaceId, branchId }: { spaceId: string; branchId: string }) {
  const { t } = useTranslation()
  const canWrite = useSpaceCapabilities(spaceId).can('cartographie:write')
  const detail = useManagedCultures(spaceId, branchId)
  return (
    <div className="stack">
      <ErrorList messages={detail.error ? errorMessages(t, detail.error) : []} />
      {detail.isPending ? <p className="muted">{t('loading')}</p> : null}
      {detail.data ? (
        // Une relecture ne remonte pas la liste (ticket 05af6fbd) : les cases cochées sont
        // gardées par-dessus la lecture (`useFormEdits`).
        <CulturesEditor
          key={`${spaceId}:${branchId}`}
          spaceId={spaceId}
          branchId={branchId}
          detail={detail.data}
          readOnly={!canWrite}
        />
      ) : null}
    </div>
  )
}

/** Ce qui s'enregistre : les codes cochés, triés pour un fichier stable. */
export function culturesToWrite(checked: ReadonlySet<string>): string[] {
  return [...checked].sort((a, b) => a.localeCompare(b))
}

function CulturesEditor({
  spaceId,
  branchId,
  detail,
  readOnly,
}: {
  spaceId: string
  branchId: string
  detail: ManagedCultures
  readOnly: boolean
}) {
  const { t, i18n } = useTranslation()
  const language = i18n.language
  const queryClient = useQueryClient()
  // Un seul champ : la liste triée des codes cochés, telle qu'elle s'enregistre.
  const server = useMemo(() => ({ cultures: culturesToWrite(new Set(detail.cultures)) }), [detail.cultures])
  const form = useFormEdits(server)
  const checked: ReadonlySet<string> = useMemo(() => new Set(form.values.cultures), [form.values.cultures])
  const [filter, setFilter] = useState('')
  // Les cultures de la liste du glossaire, et celles du fichier qui n'y sont pas (écrites à
  // la main) : rangées par nom dans la langue de l'écran.
  const all = useMemo(() => {
    const codes = [...LEXICON_CULTURES, ...detail.cultures.filter((c) => !LEXICON_CULTURES.includes(c))]
    return codes
      .map((code) => ({ code, name: cultureName(code, language) }))
      .sort((a, b) => a.name.localeCompare(b.name, language) || a.code.localeCompare(b.code))
  }, [detail.cultures, language])
  const needle = filter.trim().toLowerCase()
  const shown = needle ? all.filter((c) => c.name.toLowerCase().includes(needle) || c.code.toLowerCase().includes(needle)) : all
  const dirty = form.dirty
  const save = useMutation({
    mutationFn: async () => {
      // Ce qui part : une case cochée pendant l'envoi reste après le retour (`settle`).
      const sent = form.sending()
      await api.saveManagedCultures(spaceId, branchId, sent.cultures ?? server.cultures)
      return sent
    },
    onSuccess: async (sent) => {
      await Promise.all(
        [MANAGED_CULTURES_QUERY, 'draft', 'draftChanges'].map((k) => queryClient.invalidateQueries({ queryKey: [k] })),
      )
      form.settle(sent)
    },
  })
  const toggle = (code: string, on: boolean) =>
    form.set('cultures', (prev) => {
      const next = new Set(prev)
      if (on) next.add(code)
      else next.delete(code)
      return culturesToWrite(next)
    })
  const cancel = () => {
    form.discard()
    save.reset()
  }
  return (
    <div className="stack">
      <p className="muted">{t('managedCulturesIntro')}</p>
      {readOnly ? (
        <p className="notice" role="note">
          {t('managedCulturesReadOnly')}
        </p>
      ) : null}
      <p className="muted mono small">
        {detail.path}
        {detail.state ? <span className="badge badge-warn">{t('cartoUnpublished')}</span> : null}
      </p>
      {detail.state ? <p className="muted small">{t('definitionsModelUnpublished')}</p> : null}
      {detail.problems.length > 0 ? (
        <div className="notice" role="note">
          <p>{t('managedCulturesProblems')}</p>
          <ErrorList messages={detail.problems.map((p) => t(`errors.${p.code}`, p.args))} />
        </div>
      ) : null}
      <EditsChangedElsewhere show={form.changedElsewhere.length > 0 && !save.isPending} onReload={cancel} />
      <p role="status">
        {checked.size === 0 ? t('managedCulturesNone') : t('managedCulturesCount', { count: checked.size })}
      </p>
      <input
        className="input"
        type="search"
        aria-label={t('managedCulturesFilter')}
        placeholder={t('managedCulturesFilter')}
        value={filter}
        onChange={(e) => setFilter(e.target.value)}
      />
      <ul className="list-plain culture-grid" aria-label={t('managedCulturesList')}>
        {shown.map((c) => (
          <li key={c.code}>
            <label className="check">
              <input
                type="checkbox"
                checked={checked.has(c.code)}
                disabled={readOnly}
                onChange={(e) => toggle(c.code, e.target.checked)}
              />
              <span>
                {c.name === c.code ? c.code : c.name} <span className="pill carto-key">{c.code}</span>
              </span>
            </label>
          </li>
        ))}
      </ul>
      {shown.length === 0 ? <p className="muted">{t('managedCulturesNoMatch')}</p> : null}
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      {!readOnly ? (
        <div className="row">
          <button type="button" className="btn" disabled={!dirty} onClick={cancel}>
            {t('refCancel')}
          </button>
          <button type="button" className="btn" disabled={checked.size === 0} onClick={() => form.set('cultures', [])}>
            {t('managedCulturesClear')}
          </button>
          <BusyButton
            type="button"
            className="btn btn-primary"
            busy={save.isPending}
            busyText={t('refSaveBusy')}
            disabled={!dirty}
            onClick={() => save.mutate()}
          >
            {t('refSave')}
          </BusyButton>
        </div>
      ) : null}
    </div>
  )
}
