import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { globalCapabilities } from '../spaceCapabilities'
import type { ParsingProfile } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { CreatePanel } from '../components/CreatePanel'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { PageHeader, PageMain, SettingsCrumb } from '../components/PageHeader'
import { useSession } from '../hooks'

// « Profils de parsing » (Gael, 08/12/2026 : « Le nombre de parseurs est encore trop
// grand. Dans les réglages on va ajouter la possibilité de faire des profils de parsing
// en les regroupant. Un item peut faire partie de plusieurs profils. »). Une source Git
// choisit un profil et le suit : modifier un profil change les parseurs de toutes ses
// sources à la collecte suivante. Lecture : parsing:read ; écriture : parsing:manage.

type CodePlugin = { id: string; label: string; globs: string[] }

export function ParsingProfilesPage() {
  const { t } = useTranslation()
  const session = useSession()
  const canManage = globalCapabilities(session.data).includes('parsing:manage')
  const profiles = useQuery({ queryKey: ['parsing-profiles'], queryFn: api.listParsingProfiles })
  const codePlugins = useQuery({ queryKey: ['code-plugins'], queryFn: api.listCodePlugins })
  const plugins = codePlugins.data?.plugins ?? []
  const [creating, setCreating] = useState(false)
  const [editing, setEditing] = useState<string | null>(null)

  return (
    <PageMain>
      <PageHeader
        breadcrumb={<SettingsCrumb />}
        title={t('parsingProfilesTitle')}
        subtitle={t('parsingProfilesIntro')}
        actions={
          canManage && !creating ? (
            <button type="button" className="btn btn-primary" onClick={() => setCreating(true)}>
              {t('parsingProfileNew')}
            </button>
          ) : null
        }
      />
      <ErrorList messages={profiles.error ? errorMessages(t, profiles.error) : []} />
      <div className="page-body stack">
        {creating ? (
          <CreatePanel title={t('parsingProfileNewTitle')} onCancel={() => setCreating(false)}>
            <ProfileForm plugins={plugins} onDone={() => setCreating(false)} />
          </CreatePanel>
        ) : null}
        {profiles.data && profiles.data.profiles.length === 0 ? (
          <div className="empty-note">{t('parsingProfilesEmpty')}</div>
        ) : null}
        {(profiles.data?.profiles ?? []).map((profile) =>
          editing === profile.slug ? (
            <section key={profile.slug} className="panel panel-form stack" aria-label={profile.label}>
              <ProfileForm plugins={plugins} profile={profile} onDone={() => setEditing(null)} />
            </section>
          ) : (
            <ProfileCard
              key={profile.slug}
              profile={profile}
              plugins={plugins}
              canManage={canManage}
              onEdit={() => setEditing(profile.slug)}
            />
          ),
        )}
      </div>
    </PageMain>
  )
}

function ProfileCard({
  profile,
  plugins,
  canManage,
  onEdit,
}: {
  profile: ParsingProfile
  plugins: CodePlugin[]
  canManage: boolean
  onEdit: () => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const remove = useMutation({
    mutationFn: () => api.deleteParsingProfile(profile.slug),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['parsing-profiles'] }),
  })
  const labelOf = (id: string) => plugins.find((p) => p.id === id)?.label ?? id
  return (
    <section className="panel stack" aria-label={profile.label}>
      <div className="panel-head">
        <div>
          <h3 className="panel-title">{profile.label}</h3>
          <span className="muted mono small">{profile.slug}</span>
        </div>
        {canManage ? (
          <div className="row">
            <button type="button" className="btn btn-sm" onClick={onEdit}>
              {t('parsingProfileEdit')}
            </button>
            <BusyButton
              type="button"
              className="btn btn-sm btn-danger"
              busy={remove.isPending}
              busyText={t('parsingProfileDeleteBusy')}
              onClick={() => {
                // Suppression : toujours une confirmation ; les sources qui suivent le
                // profil ne se collectent plus tant qu'elles n'en ont pas choisi un autre.
                if (window.confirm(t('parsingProfileDeleteConfirm', { label: profile.label }))) remove.mutate()
              }}
            >
              {t('delete')}
            </BusyButton>
          </div>
        ) : null}
      </div>
      <ul className="parsing-profile-parsers" aria-label={t('fieldParsers')}>
        {profile.parsers.map((id) => (
          <li key={id} className="pill">
            {labelOf(id)}
          </li>
        ))}
      </ul>
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
    </section>
  )
}

function ProfileForm({
  plugins,
  profile,
  onDone,
}: {
  plugins: CodePlugin[]
  profile?: ParsingProfile
  onDone: () => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const pair = useLabelSlug({ label: profile?.label, slug: profile?.slug })
  const [parsers, setParsers] = useState<string[]>(profile?.parsers ?? [])
  const toggle = (id: string) =>
    setParsers((cur) => (cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]))
  // Ordre des parseurs : celui de l'installation, pas celui des clics.
  const ordered = plugins.map((p) => p.id).filter((id) => parsers.includes(id))
  const save = useMutation({
    mutationFn: () =>
      profile
        ? api.updateParsingProfile(profile.slug, { label: pair.label, parsers: ordered })
        : api.createParsingProfile({ slug: pair.finalSlug, label: pair.label, parsers: ordered }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['parsing-profiles'] })
      onDone()
    },
  })
  return (
    <form
      className="stack"
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate()
      }}
    >
      <LabelSlugFields
        idPrefix={`pp-${profile?.slug ?? 'new'}`}
        state={pair}
        labelText={t('colLabel')}
        slugText={t('colSlug')}
        slugLocked={!!profile}
      />
      <div className="field">
        <span className="field-label">{t('fieldParsers')}</span>
        <div className="parser-grid">
          {plugins.map((plugin) => (
            <label key={plugin.id} className="parser-option">
              <input type="checkbox" checked={parsers.includes(plugin.id)} onChange={() => toggle(plugin.id)} />
              <span>
                {plugin.label}
                <span className="parser-globs muted mono small">{plugin.globs.join(', ')}</span>
              </span>
            </label>
          ))}
        </div>
      </div>
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      <div className="row">
        <BusyButton
          type="submit"
          className="btn btn-primary"
          busy={save.isPending}
          busyText={t('parsingProfileSaveBusy')}
          disabled={!pair.label.trim() || !pair.finalSlug || ordered.length === 0}
        >
          {t('save')}
        </BusyButton>
        {profile ? (
          <button type="button" className="btn" onClick={onDone}>
            {t('cancel')}
          </button>
        ) : null}
      </div>
    </form>
  )
}
