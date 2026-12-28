import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { ADMIN_ONLY, api } from '../apiClient'
import { globalCapabilities } from '../spaceCapabilities'
import type { AppSetting } from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { EditsChangedElsewhere } from '../components/EditsChangedElsewhere'
import { useFormEdits } from '../formEdits'
import { PageHeader, PageMain, SettingsCrumb } from '../components/PageHeader'
import { useSession } from '../hooks'
import { UnsavedProvider, useUnsaved } from '../referentiels/unsaved'

// Page « Paramètres » (Réglages, ticket ae8fc4b6) : les paramètres généraux de
// l'application. Chacun a une valeur par défaut dans la configuration du serveur ;
// une valeur posée ici prime, sans redémarrage. Lecture : settings:read ;
// modification : settings:write, sauf l'adresse publique (administrateur seulement).
//
// Chaque ligne garde sa saisie à part de la lecture (`useFormEdits`, cause B du ticket
// a4bc300a) : une relecture ne la remplace plus, ni au retour d'un enregistrement (une frappe
// faite pendant l'envoi reste). « Revenir au défaut » abandonne la saisie de la ligne.

const KB = 1024

export function ParametersPage() {
  // Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : chaque ligne déclare
  // sa saisie ; la fenêtre les nomme, et « Enregistrer et quitter » les enregistre l'une après
  // l'autre. Sans ce registre, `useUnsaved` ne déclare rien.
  return (
    <UnsavedProvider>
      <ParametersScreen />
    </UnsavedProvider>
  )
}

function ParametersScreen() {
  const { t } = useTranslation()
  const session = useSession()
  const capabilities = globalCapabilities(session.data)
  const canWrite = capabilities.includes('settings:write')
  // L'adresse publique mène les liens des mails, jetons compris : un compte de réglages
  // qui y mettait la sienne prenait le compte de l'administrateur (le serveur refuse).
  const isAdmin = capabilities.includes(ADMIN_ONLY)
  const [messages, setMessages] = useState<string[]>([])
  const [notice, setNotice] = useState('')
  const settings = useQuery({ queryKey: ['app-settings'], queryFn: api.listSettings })

  return (
    <PageMain>
      <PageHeader breadcrumb={<SettingsCrumb />} title={t('parametersTitle')} subtitle={t('parametersSubtitle')} />
      <ErrorList messages={messages} />
      {notice ? <p role="status">{notice}</p> : null}
      <div className="panel">
        <table className="table">
          <thead>
            <tr>
              <th>{t('colParam')}</th>
              <th>{t('colValue')}</th>
              <th aria-label={t('colActions')} />
            </tr>
          </thead>
          <tbody>
            <AppTitleRow
              canWrite={canWrite}
              onSaved={(msg) => {
                setMessages([])
                setNotice(msg)
              }}
              onError={(msgs) => {
                setNotice('')
                setMessages(msgs)
              }}
            />
            <PublicUrlRow
              canWrite={isAdmin}
              onSaved={(msg) => {
                setMessages([])
                setNotice(msg)
              }}
              onError={(msgs) => {
                setNotice('')
                setMessages(msgs)
              }}
            />
            <ImportApiHostsRow
              canWrite={canWrite}
              onSaved={(msg) => {
                setMessages([])
                setNotice(msg)
              }}
              onError={(msgs) => {
                setNotice('')
                setMessages(msgs)
              }}
            />
            {(settings.data?.settings ?? []).map((setting) => (
              <SettingRow
                key={setting.key}
                setting={setting}
                canWrite={canWrite}
                onSaved={(msg) => {
                  setMessages([])
                  setNotice(msg)
                }}
                onError={(msgs) => {
                  setNotice('')
                  setMessages(msgs)
                }}
              />
            ))}
          </tbody>
        </table>
      </div>
    </PageMain>
  )
}

/** Un paramètre entier : une taille saisie en Ko et rangée en octets, ou une durée en
 * minutes (l'intervalle de la file de validation, enabler 6b171b74). */
function SettingRow({
  setting,
  canWrite,
  onSaved,
  onError,
}: {
  setting: AppSetting
  canWrite: boolean
  onSaved: (notice: string) => void
  onError: (messages: string[]) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const unit = setting.unit ?? 'bytes'
  const scale = unit === 'bytes' ? KB : 1
  const shown = String(Math.round(setting.value / scale))
  const read = useMemo(() => ({ value: shown }), [shown])
  const form = useFormEdits(read)
  const value = form.values.value
  const setValue = (next: string) => form.set('value', next)
  const entered = Number(value)
  const valid =
    /^\d+$/.test(value.trim()) && entered * scale >= setting.minimum && entered * scale <= setting.maximum
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['app-settings'] })

  const save = useMutation({
    mutationFn: async () => {
      const sent = form.sending()
      await api.setSetting(setting.key, Number(sent.value ?? shown) * scale)
      return sent
    },
    onSuccess: async (sent) => {
      onSaved(t('parametersSaved'))
      await refresh()
      form.settle(sent)
    },
    onError: (err) => onError(errorMessages(t, err)),
  })
  const reset = useMutation({
    mutationFn: () => api.resetSetting(setting.key),
    onSuccess: async () => {
      onSaved(t('parametersReset'))
      await refresh()
      form.discard()
    },
    onError: (err) => onError(errorMessages(t, err)),
  })
  const label = t(`parameter_${setting.key}`, { defaultValue: setting.key })
  useUnsaved(
    `parameters:setting:${setting.key}`,
    { label, dirty: canWrite && form.dirty, saveable: valid, saving: save.isPending },
    () => save.mutateAsync(),
    form.discard,
  )
  // Chaque réglage dit sa propre unité, dans le texte « Par défaut » comme à côté de la
  // saisie : Ko, minutes, jours, ou l'état d'un interrupteur.
  const unitLabel = unit === 'bytes' ? t('parametersUnitKb') : unit === 'days' ? t('parametersUnitDays') : t('parametersUnitMinutes')
  const defaultShown =
    unit === 'switch'
      ? setting.default
        ? t('parametersSwitchOn')
        : t('parametersSwitchOff')
      : `${Math.round(setting.default / scale)} ${unitLabel}`

  // Une écriture faite ailleurs sur la valeur modifiée ici (cause B, ticket a4bc300a).
  const changedElsewhere = form.changedElsewhere.length > 0
  return (
    <tr>
      <td>
        <strong>{label}</strong>
        <div className="muted small">{t(`parameterDoc_${setting.key}`, { defaultValue: '' })}</div>
        <div className="muted small">
          {t('parametersDefault', { value: defaultShown })} ·{' '}
          {setting.source === 'page'
            ? t('parametersFromPage', { who: setting.updated_by ?? '' })
            : t('parametersFromConfig')}
        </div>
      </td>
      <td>
        {unit === 'switch' ? (
          // Un interrupteur (0 ou 1) : la copie des journaux en base (08/12/2026).
          <label className="row" style={{ gap: 6, alignItems: 'center' }}>
            <input
              type="checkbox"
              aria-label={label}
              checked={value === '1'}
              disabled={!canWrite}
              onChange={(e) => setValue(e.target.checked ? '1' : '0')}
            />
            <span className="muted">{value === '1' ? t('parametersSwitchOn') : t('parametersSwitchOff')}</span>
          </label>
        ) : (
          <div className="row" style={{ gap: 6, alignItems: 'center' }}>
            <input
              className="input mono"
              style={{ maxWidth: 120 }}
              aria-label={label}
              inputMode="numeric"
              value={value}
              readOnly={!canWrite}
              onChange={(e) => setValue(e.target.value)}
            />
            <span className="muted">{unitLabel}</span>
          </div>
        )}
        {!valid ? (
          <div className="text-danger small">
            {t('parametersRange', {
              minimum: Math.round(setting.minimum / scale),
              maximum: Math.round(setting.maximum / scale),
              unit: unitLabel,
            })}
          </div>
        ) : null}
        <EditsChangedElsewhere show={changedElsewhere && !save.isPending} onReload={form.discard} />
      </td>
      <td>
        {canWrite ? (
          <div className="row" style={{ gap: 6 }}>
            <button
              type="button"
              className="btn btn-sm btn-primary"
              disabled={save.isPending || !valid || value === shown}
              onClick={() => save.mutate()}
            >
              {t('saveValue')}
            </button>
            {setting.source === 'page' ? (
              <button
                type="button"
                className="btn btn-sm"
                disabled={reset.isPending}
                onClick={() => reset.mutate()}
              >
                {t('parametersResetButton')}
              </button>
            ) : null}
          </div>
        ) : null}
      </td>
    </tr>
  )
}

/**
 * L'adresse publique de l'application (ticket 8d42cd94) : liens des mails, URL de retour
 * OIDC, surface MCP. Réglée ici depuis le 03/12/2026 (Gael : « bouge ce paramètre dans
 * le menu Réglages / Paramètres ») ; elle était sur la page Inscriptions. Un texte, pas
 * un entier : sa propre route (`/api/public-url`). Vide : la configuration du serveur
 * (PUBLIC_BASE_URL) décide ; effet immédiat, sans redémarrage. Modifiable par un
 * administrateur seulement (`canWrite`) : les liens des mails, avec leur jeton, y mènent.
 */
function PublicUrlRow({
  canWrite,
  onSaved,
  onError,
}: {
  canWrite: boolean
  onSaved: (notice: string) => void
  onError: (messages: string[]) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const state = useQuery({ queryKey: ['public-url'], queryFn: api.getPublicUrl })
  const saved = state.data?.public_url ?? ''
  const read = useMemo(() => ({ value: saved }), [saved])
  const form = useFormEdits(read)
  const value = form.values.value
  // `resetting` : « Revenir au défaut » envoie une adresse vide et abandonne la saisie.
  const save = useMutation({
    mutationFn: async (resetting: boolean) => {
      const sent = resetting ? {} : form.sending()
      const next = resetting ? '' : (sent.value ?? saved).trim()
      return { data: await api.savePublicUrl(next), next, sent, resetting }
    },
    onSuccess: async ({ data, next, sent, resetting }) => {
      queryClient.setQueryData(['public-url'], data)
      if (resetting) form.discard()
      else form.settle(sent)
      // La page Inscriptions montre l'adresse utilisée : elle se relit.
      await queryClient.invalidateQueries({ queryKey: ['signup-settings'] })
      onSaved(next ? t('parametersSaved') : t('parametersReset'))
    },
    onError: (err) => onError(errorMessages(t, err)),
  })
  const label = t('signupPublicUrl')
  useUnsaved(
    'parameters:public-url',
    { label, dirty: canWrite && form.dirty, saveable: true, saving: save.isPending },
    () => save.mutateAsync(false),
    form.discard,
  )
  const data = state.data
  // Comparée sous la forme enregistrée : la relecture de ce qu'on vient d'envoyer ne passe
  // pas pour une écriture faite ailleurs (cause B, ticket a4bc300a).
  const changedElsewhere = form.edited('value') && form.base('value').trim() !== saved.trim()
  return (
    <tr>
      <td>
        <strong>{label}</strong>
        <div className="muted small">{t('signupPublicUrlHint')}</div>
        {data ? (
          <div className="muted small">
            {data.public_url_effective
              ? t(`signupPublicUrlUsed_${data.public_url_source}`, { url: data.public_url_effective })
              : t('signupPublicUrlUsed_none')}
          </div>
        ) : null}
        {!canWrite ? <div className="muted small">{t('parametersPublicUrlAdminOnly')}</div> : null}
      </td>
      <td>
        <input
          className="input"
          aria-label={label}
          placeholder={data?.public_url_configured || 'https://studio.exemple.fr'}
          value={value}
          readOnly={!canWrite}
          onChange={(e) => form.set('value', e.target.value)}
        />
        <EditsChangedElsewhere show={changedElsewhere && !save.isPending} onReload={form.discard} />
      </td>
      <td>
        {canWrite ? (
          <div className="row" style={{ gap: 6 }}>
            <button
              type="button"
              className="btn btn-sm btn-primary"
              aria-label={t('parametersPublicUrlSave')}
              disabled={save.isPending || !data || value.trim() === saved}
              onClick={() => save.mutate(false)}
            >
              {t('saveValue')}
            </button>
            {saved ? (
              <button
                type="button"
                className="btn btn-sm"
                aria-label={t('parametersPublicUrlReset')}
                disabled={save.isPending}
                onClick={() => save.mutate(true)}
              >
                {t('parametersResetButton')}
              </button>
            ) : null}
          </div>
        ) : null}
      </td>
    </tr>
  )
}

/** Une entrée par ligne, sans les lignes vides ni les blancs autour. */
function hostLines(text: string): string[] {
  return text
    .split('\n')
    .map((line) => line.trim())
    .filter((line) => line !== '')
}

/**
 * Les adresses internes admises des imports par API (décision de Gael du 11/12/2026, ticket
 * 5172f09c) : une entrée par ligne, nom d'hôte, adresse IP ou plage d'un réseau privé. Le
 * serveur vérifie chaque entrée et rend la liste mise en forme. Vide : les imports par API
 * n'appellent que des adresses publiques (comportement par défaut).
 */
function ImportApiHostsRow({
  canWrite,
  onSaved,
  onError,
}: {
  canWrite: boolean
  onSaved: (notice: string) => void
  onError: (messages: string[]) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const state = useQuery({ queryKey: ['import-api-hosts'], queryFn: api.getImportApiHosts })
  const saved = (state.data?.hosts ?? []).join('\n')
  const read = useMemo(() => ({ value: saved }), [saved])
  const form = useFormEdits(read)
  const value = form.values.value
  // `resetting` : « Revenir au défaut » envoie une liste vide et abandonne la saisie.
  const save = useMutation({
    mutationFn: async (resetting: boolean) => {
      const sent = resetting ? {} : form.sending()
      const next = resetting ? [] : hostLines(sent.value ?? saved)
      return { data: await api.saveImportApiHosts(next), sent, resetting }
    },
    onSuccess: ({ data, sent, resetting }) => {
      queryClient.setQueryData(['import-api-hosts'], data)
      if (resetting) form.discard()
      else form.settle(sent)
      onSaved(data.hosts.length ? t('parametersSaved') : t('parametersReset'))
    },
    onError: (err) => onError(errorMessages(t, err)),
  })
  const label = t('parametersImportApiHosts')
  useUnsaved(
    'parameters:import-api-hosts',
    { label, dirty: canWrite && form.dirty, saveable: true, saving: save.isPending },
    () => save.mutateAsync(false),
    form.discard,
  )
  const entered = hostLines(value)
  // Comparée sous la forme enregistrée : la relecture de ce qu'on vient d'envoyer ne passe
  // pas pour une écriture faite ailleurs (cause B, ticket a4bc300a).
  const changedElsewhere = form.edited('value') && hostLines(form.base('value')).join('\n') !== saved
  return (
    <tr>
      <td>
        <strong>{label}</strong>
        <div className="muted small">{t('parametersImportApiHostsHint')}</div>
      </td>
      <td>
        <textarea
          className="input mono"
          aria-label={label}
          rows={4}
          placeholder={'api.interne.exemple\n10.20.0.0/16'}
          value={value}
          readOnly={!canWrite}
          onChange={(e) => form.set('value', e.target.value)}
        />
        <EditsChangedElsewhere show={changedElsewhere && !save.isPending} onReload={form.discard} />
      </td>
      <td>
        {canWrite ? (
          <div className="row" style={{ gap: 6 }}>
            <button
              type="button"
              className="btn btn-sm btn-primary"
              aria-label={t('parametersImportApiHostsSave')}
              disabled={save.isPending || !state.data || entered.join('\n') === saved}
              onClick={() => save.mutate(false)}
            >
              {t('saveValue')}
            </button>
            {saved ? (
              <button
                type="button"
                className="btn btn-sm"
                aria-label={t('parametersImportApiHostsReset')}
                disabled={save.isPending}
                onClick={() => save.mutate(true)}
              >
                {t('parametersResetButton')}
              </button>
            ) : null}
          </div>
        ) : null}
      </td>
    </tr>
  )
}

/** Le nom de l'application (Gael, 10/12/2026) : il remplace « Ossie Studio » dans la barre
 * de navigation, l'onglet du navigateur et l'accueil, pour tout le monde, dès
 * l'enregistrement. Vide : le nom par défaut. */
function AppTitleRow({
  canWrite,
  onSaved,
  onError,
}: {
  canWrite: boolean
  onSaved: (notice: string) => void
  onError: (messages: string[]) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const state = useQuery({ queryKey: ['app-title'], queryFn: api.getAppTitle })
  const saved = state.data?.title ?? ''
  const read = useMemo(() => ({ value: saved }), [saved])
  const form = useFormEdits(read)
  const value = form.values.value
  // `resetting` : « Revenir au défaut » envoie un nom vide et abandonne la saisie.
  const save = useMutation({
    mutationFn: async (resetting: boolean) => {
      const sent = resetting ? {} : form.sending()
      const next = resetting ? '' : (sent.value ?? saved).trim()
      return { data: await api.saveAppTitle(next), sent, resetting }
    },
    onSuccess: ({ data, sent, resetting }) => {
      // Même cache que la marque : la barre change aussitôt, sans recharger.
      queryClient.setQueryData(['app-title'], data)
      if (resetting) form.discard()
      else form.settle(sent)
      onSaved(data.title ? t('parametersSaved') : t('parametersReset'))
    },
    onError: (err) => onError(errorMessages(t, err)),
  })
  const label = t('parametersAppTitle')
  useUnsaved(
    'parameters:app-title',
    { label, dirty: canWrite && form.dirty, saveable: true, saving: save.isPending },
    () => save.mutateAsync(false),
    form.discard,
  )
  // Comparée sous la forme enregistrée : la relecture de ce qu'on vient d'envoyer ne passe
  // pas pour une écriture faite ailleurs (cause B, ticket a4bc300a).
  const changedElsewhere = form.edited('value') && form.base('value').trim() !== saved.trim()
  return (
    <tr>
      <td>
        <strong>{label}</strong>
        <div className="muted small">{t('parametersAppTitleHint')}</div>
      </td>
      <td>
        <input
          className="input"
          aria-label={label}
          placeholder={t('appName')}
          maxLength={60}
          value={value}
          readOnly={!canWrite}
          onChange={(e) => form.set('value', e.target.value)}
        />
        <EditsChangedElsewhere show={changedElsewhere && !save.isPending} onReload={form.discard} />
      </td>
      <td>
        {canWrite ? (
          <div className="row" style={{ gap: 6 }}>
            <button
              type="button"
              className="btn btn-sm btn-primary"
              aria-label={t('parametersAppTitleSave')}
              disabled={save.isPending || !state.data || value.trim() === saved}
              onClick={() => save.mutate(false)}
            >
              {t('saveValue')}
            </button>
            {saved ? (
              <button
                type="button"
                className="btn btn-sm"
                aria-label={t('parametersAppTitleReset')}
                disabled={save.isPending}
                onClick={() => save.mutate(true)}
              >
                {t('parametersResetButton')}
              </button>
            ) : null}
          </div>
        ) : null}
      </td>
    </tr>
  )
}
