import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api } from '../apiClient'
import type { DmnSettings, DmnSettingsAnswer, DmnShapeStyle } from '../apiClient'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { IconButton } from '../components/IconButton'
import { NoBranchNote } from '../components/NoBranchNote'
import { WikiHelp } from '../components/WikiHelp'
import { errorMessages } from '../errors'
import { useWorkspace } from '../workspace'
import { DECISIONS_TAB_PATH } from './DecisionsTab'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { useFormEdits } from '../formEdits'
import { EditsChangedElsewhere } from '../components/EditsChangedElsewhere'
import { UnsavedProvider, useUnsaved } from '../referentiels/unsaved'

// Écran « Personnalisation des diagrammes DMN » (ticket 78636c31, Gael le 05/12 : « il faut un
// endroit dans la configuration pour paramétrer la personnalisation des diagram dmn »). Deux
// parties sur les mêmes lignes, les types ArchiMate d'objet de l'espace : (a) les éléments
// DMN qui les admettent — une colonne sans case cochée admet tous les objets (« par défaut tu
// mets tous les objets ») ; (b) le style des formes. Le réglage part au brouillon d'un bloc, à
// « Enregistrer ». Réservé à `cartographie:write` (route et API).

export const DMN_SETTINGS_PATH = '/cartographie/personnalisation-dmn'
const ELEMENTS = ['input_data', 'knowledge_source', 'decision', 'business_knowledge_model'] as const
type Element = (typeof ELEMENTS)[number]
const COLORS = ['fond', 'trait', 'police'] as const
const PATTERNS = ['solid', 'dashed', 'dotted'] as const

export function DmnSettingsPage() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  if (!ws.spaceId || !ws.branchId) {
    return <main>{ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <div className="empty-note">{t('noSpaceYet')}</div>}</main>
  }
  return (
    <UnsavedProvider>
      <SettingsScreen spaceId={ws.spaceId} branchId={ws.branchId} />
    </UnsavedProvider>
  )
}

function SettingsScreen({ spaceId, branchId }: { spaceId: string; branchId: string }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const key = ['dmn-settings', spaceId, branchId]
  // Le menu ouvre la page sur l'union des droits (pour pouvoir changer d'espace) ; la
  // lecture et l'enregistrement exigent `cartographie:write` dans CET espace (ticket
  // 86c29891). Sans lui, ni lecture vouée au 403, ni « Enregistrer » : un message.
  const space = useSpaceCapabilities(spaceId)
  const canWrite = space.can('cartographie:write')
  const answer = useQuery({ queryKey: key, queryFn: () => api.getDmnSettings(spaceId, branchId), enabled: canWrite })
  const save = useMutation({
    mutationFn: (body: DmnSettings) => api.saveDmnSettings(spaceId, branchId, body),
    onSuccess: async (saved) => {
      queryClient.setQueryData(key, saved)
      // La boîte à outils, « Rattacher » et les styles des décisions en dépendent.
      await Promise.all(['carto-decision', 'draft', 'draftChanges'].map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
    },
  })
  return (
    <main>
      <div className="breadcrumb">
        {t('cartoTitle')} › <Link to={DECISIONS_TAB_PATH}>{t('cartoTabDecisions')}</Link> › {t('dmnSettingsTitle')}
      </div>
      <ErrorList messages={answer.error ? errorMessages(t, answer.error) : []} />
      {space.pending || answer.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {!space.pending && !canWrite ? <div className="empty-note">{t('spaceNoWriteRight')}</div> : null}
      {canWrite && answer.data ? (
        // Une relecture ne remonte pas le formulaire (ticket 05af6fbd) : la saisie est gardée
        // par-dessus la lecture (`useFormEdits`) ; seul un autre espace ou une autre branche
        // en ouvre un neuf.
        <SettingsForm
          key={`${spaceId}:${branchId}`}
          answer={answer.data}
          saving={save.isPending}
          error={save.error}
          onSave={(body) => save.mutateAsync(body)}
        />
      ) : null}
    </main>
  )
}

function SettingsForm({
  answer,
  saving,
  error,
  onSave,
}: {
  answer: DmnSettingsAnswer
  saving: boolean
  error: unknown
  onSave: (body: DmnSettings) => Promise<unknown>
}) {
  const { t } = useTranslation()
  // Deux champs, les éléments admis et les styles : l'un modifié ici n'écrase pas l'autre
  // changé ailleurs.
  const form = useFormEdits<DmnSettings>(answer.reglages)
  const draft = form.values
  const dirty = form.dirty
  const admitted = (element: Element) => draft.admis[element] ?? []
  const toggle = (element: Element, archimate: string, on: boolean) =>
    form.set('admis', (prev) => {
      const current = prev[element] ?? []
      const next = on ? [...current, archimate] : current.filter((n) => n !== archimate)
      const admis = { ...prev }
      // Plus aucune case : l'élément n'est plus réglé, donc admet tous les objets.
      if (next.length > 0) admis[element] = next.sort()
      else delete admis[element]
      return admis
    })
  const setStyle = (archimate: string, patch: Partial<DmnShapeStyle>) =>
    form.set('styles', (prev) => {
      const merged: DmnShapeStyle = { ...prev[archimate], ...patch }
      const style = Object.fromEntries(Object.entries(merged).filter(([, v]) => v)) as DmnShapeStyle
      const styles = { ...prev }
      if (Object.keys(style).length > 0) styles[archimate] = style
      else delete styles[archimate]
      return styles
    })
  // Critère 9 : un type réglé sans plus aucun type de l'espace dessus se retire d'ici.
  const remove = (archimate: string) => {
    form.set('admis', (prev) =>
      Object.fromEntries(
        Object.entries(prev)
          .map(([k, names]) => [k, (names ?? []).filter((n) => n !== archimate)] as const)
          .filter(([, names]) => names.length > 0),
      ),
    )
    form.set('styles', (prev) => {
      const styles = { ...prev }
      delete styles[archimate]
      return styles
    })
  }
  /** « Enregistrer » : une case cochée pendant l'envoi reste après le retour (`settle`). */
  const saveNow = () => {
    const sent = form.sending()
    return onSave({ ...answer.reglages, ...sent }).then(() => form.settle(sent))
  }
  // Le refus s'affiche sous l'en-tête ; la saisie reste.
  const submit = () => void saveNow().catch(() => undefined)
  // Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : quitter l'écran avec
  // un réglage non enregistré le demande ; « Enregistrer et quitter » passe par le même envoi.
  useUnsaved('dmn-settings', { label: t('dmnSettingsTitle'), dirty, saveable: true }, saveNow, form.discard)
  const absents = answer.absents.filter((n) => ELEMENTS.some((e) => admitted(e).includes(n)) || draft.styles[n])
  return (
    <>
      <div className="page-head">
        <div>
          <h1 className="page-title">{t('dmnSettingsTitle')}</h1>
          <p className="page-sub">{t('dmnSettingsSubtitle')}</p>
        </div>
        <div className="page-actions">
          <WikiHelp topic="dmnSettings" />
          <Link to={DECISIONS_TAB_PATH} className="btn">
            {t('cartoBackToDecisions')}
          </Link>
          <BusyButton type="button" className="btn btn-primary" busy={saving} busyText={t('cartoModelSaveBusy')} disabled={!dirty} onClick={submit}>
            {t('cartoModelSave')}
          </BusyButton>
        </div>
      </div>
      <EditsChangedElsewhere show={form.changedElsewhere.length > 0 && !saving} onReload={form.discard} />
      <ErrorList messages={error ? errorMessages(t, error) : []} />
      {answer.problems.length > 0 ? (
        <ErrorList messages={answer.problems.map((p) => t('dmnSettingsProblem', { detail: p.detail }))} />
      ) : null}
      {absents.length > 0 ? (
        <section className="panel carto-section" aria-label={t('dmnSettingsAbsent')}>
          <h2 className="carto-detail-title">{t('dmnSettingsAbsent')}</h2>
          <p className="muted small">{t('dmnSettingsAbsentHint')}</p>
          <ul className="carto-problems">
            {absents.map((name) => (
              <li key={name}>
                <span className="mono">{name}</span>{' '}
                <button type="button" className="btn btn-sm" onClick={() => remove(name)}>
                  {t('dmnSettingsRemove', { name })}
                </button>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      <section className="panel carto-section" aria-label={t('dmnSettingsAdmitted')}>
        <h2 className="carto-detail-title">{t('dmnSettingsAdmitted')}</h2>
        <p className="muted small">{t('dmnSettingsAdmittedHint')}</p>
        <div className="dmn-settings-scroll">
          <table className="table">
            <thead>
              <tr>
                <th>{t('dmnSettingsType')}</th>
                {ELEMENTS.map((e) => (
                  <th key={e}>
                    {t(`dmnSettingsElement_${e}`)}
                    {admitted(e).length === 0 ? <div className="muted small">{t('dmnSettingsAll')}</div> : null}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {answer.types.map((row) => (
                <tr key={row.archimate}>
                  <td>
                    <strong>{row.label}</strong>
                    <div className="muted small">{row.types.map((ty) => ty.title).join(', ')}</div>
                  </td>
                  {ELEMENTS.map((e) => (
                    <td key={e}>
                      <input
                        type="checkbox"
                        aria-label={t('dmnSettingsAdmit', { type: row.label, element: t(`dmnSettingsElement_${e}`) })}
                        checked={admitted(e).includes(row.archimate)}
                        onChange={(ev) => toggle(e, row.archimate, ev.target.checked)}
                      />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <section className="panel carto-section" aria-label={t('dmnSettingsStyles')}>
        <h2 className="carto-detail-title">{t('dmnSettingsStyles')}</h2>
        <p className="muted small">{t('dmnSettingsStylesHint')}</p>
        <div className="dmn-settings-scroll">
          <table className="table">
            <thead>
              <tr>
                <th>{t('dmnSettingsType')}</th>
                {COLORS.map((c) => (
                  <th key={c}>{t(`dmnSettingsColor_${c}`)}</th>
                ))}
                <th>{t('dmnSettingsPattern')}</th>
              </tr>
            </thead>
            <tbody>
              {answer.types.map((row) => {
                const style = draft.styles[row.archimate] ?? {}
                return (
                  <tr key={row.archimate}>
                    <td>
                      <strong>{row.label}</strong>
                    </td>
                    {COLORS.map((c) => (
                      <td key={c}>
                        <ColorCell
                          label={t('dmnSettingsColorOf', { color: t(`dmnSettingsColor_${c}`), type: row.label })}
                          value={style[c]}
                          onChange={(value) => setStyle(row.archimate, { [c]: value })}
                        />
                      </td>
                    ))}
                    <td>
                      <select
                        className="input"
                        aria-label={t('dmnSettingsPatternOf', { type: row.label })}
                        value={style.motif ?? ''}
                        onChange={(ev) => setStyle(row.archimate, { motif: (ev.target.value || undefined) as DmnShapeStyle['motif'] })}
                      >
                        <option value="">{t('dmnSettingsStandard')}</option>
                        {PATTERNS.map((p) => (
                          <option key={p} value={p}>
                            {t(`dmnSettingsPattern_${p}`)}
                          </option>
                        ))}
                      </select>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </section>
    </>
  )
}

/** Une couleur choisie au sélecteur du navigateur : toujours `#rrggbb` (critère 8 — aucune
 * saisie libre à valider). Sans couleur : l'apparence standard, et un bouton pour en choisir. */
function ColorCell({ label, value, onChange }: { label: string; value?: string; onChange: (value: string | undefined) => void }) {
  const { t } = useTranslation()
  if (!value) {
    return (
      <button type="button" className="btn btn-sm" aria-label={label} onClick={() => onChange('#ffffff')}>
        {t('dmnSettingsStandard')}
      </button>
    )
  }
  return (
    <span className="row">
      <input type="color" aria-label={label} value={value} onChange={(ev) => onChange(ev.target.value)} />
      <IconButton icon="close" plain label={t('dmnSettingsClear', { what: label })} onClick={() => onChange(undefined)} />
    </span>
  )
}
