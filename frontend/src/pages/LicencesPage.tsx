import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, type LicenceComponent, type LicenceFile } from '../apiClient'

// Page « Licences » (ticket d66ecb98, Gael : « une page qui liste toutes les licences de
// tous les composants »). Ossie Studio est sous licence MIT ; les composants qu'il
// embarque imposent souvent de reproduire leur licence et leur copyright. Les deux listes
// sont produites au build des images (serveur : `python -m ossie_studio.licences` ;
// interface : `scripts/licences.mjs`), jamais tenues à la main. Page publique : elle se lit
// aussi depuis l'écran de connexion.

/** Licence à faire examiner par un humain (copyleft), sans rien bloquer. */
export function isCopyleft(license: string): boolean {
  return /\b(A|L)?GPL/i.test(license)
}

// Images de base des conteneurs : leurs licences sont celles de leurs distributions,
// une mention et un lien suffisent.
const BASES = [
  { name: 'python:3.12-slim (Debian)', url: 'https://hub.docker.com/_/python' },
  { name: 'nginx:1.27-alpine', url: 'https://hub.docker.com/_/nginx' },
  { name: 'GitHub Copilot CLI', url: 'https://github.com/github/copilot-cli' },
]

function Section({ title, file, filter }: { title: string; file: LicenceFile | null | undefined; filter: string }) {
  const { t } = useTranslation()
  const rows = (file?.components ?? []).filter(
    (c) => !filter || c.name.toLowerCase().includes(filter) || c.license.toLowerCase().includes(filter),
  )
  return (
    <section className="stack" aria-label={title}>
      <h2 className="carto-detail-title">
        {title} {file ? <span className="muted small">({rows.length})</span> : null}
      </h2>
      {file === undefined ? <p className="muted">{t('loading')}</p> : null}
      {file === null ? <p className="empty-note">{t('licencesNotGenerated')}</p> : null}
      {file && rows.length > 0 ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('licencesName')}</th>
                <th>{t('licencesVersion')}</th>
                <th>{t('licencesLicence')}</th>
                <th>{t('licencesText')}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((c) => (
                <Row key={`${c.name}@${c.version}`} component={c} />
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  )
}

function Row({ component: c }: { component: LicenceComponent }) {
  const { t } = useTranslation()
  return (
    <tr>
      <td>{c.url ? <a href={c.url} target="_blank" rel="noreferrer">{c.name}</a> : c.name}</td>
      <td className="mono small">{c.version}</td>
      <td>
        {c.license || <span className="badge badge-warn">{t('licencesToCheck')}</span>}
        {isCopyleft(c.license) ? <span className="badge badge-warn"> {t('licencesCopyleft')}</span> : null}
      </td>
      <td>
        {c.text ? (
          <details>
            <summary>{t('licencesShowText')}</summary>
            <pre className="mono small licences-text">{c.text}</pre>
          </details>
        ) : (
          <span className="muted small">{t('licencesNoText')}</span>
        )}
      </td>
    </tr>
  )
}

export function LicencesPage() {
  const { t } = useTranslation()
  const server = useQuery({ queryKey: ['licences', 'server'], queryFn: api.getLicences })
  const front = useQuery({ queryKey: ['licences', 'interface'], queryFn: api.getInterfaceLicences })
  const [search, setSearch] = useState('')
  const filter = search.trim().toLowerCase()
  const serverFile = server.isPending ? undefined : (server.data?.server ?? null)
  const frontFile = front.isPending ? undefined : (front.data ?? null)
  const counts = useMemo(() => {
    const all = [...(serverFile?.components ?? []), ...(frontFile?.components ?? [])]
    const map = new Map<string, number>()
    for (const c of all) map.set(c.license || t('licencesToCheck'), (map.get(c.license || t('licencesToCheck')) ?? 0) + 1)
    return [...map.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
  }, [serverFile, frontFile, t])
  return (
    <main className="stack">
      <h1 className="page-title">{t('licencesTitle')}</h1>
      <p>{t('licencesIntro')}</p>
      <p className="muted small">
        {t('licencesBases')}{' '}
        {BASES.map((b, i) => (
          <span key={b.name}>
            {i > 0 ? ', ' : ''}
            <a href={b.url} target="_blank" rel="noreferrer">{b.name}</a>
          </span>
        ))}
      </p>
      <input
        className="input"
        type="search"
        aria-label={t('licencesSearch')}
        placeholder={t('licencesSearch')}
        value={search}
        onChange={(e) => setSearch(e.target.value)}
      />
      {counts.length > 0 ? (
        <p className="row small" aria-label={t('licencesCounts')}>
          {counts.map(([license, count]) => (
            <button key={license} type="button" className="btn btn-sm" onClick={() => setSearch(license)}>
              {license} · {count}
            </button>
          ))}
        </p>
      ) : null}
      <Section title={t('licencesServer')} file={serverFile} filter={filter} />
      <Section title={t('licencesInterface')} file={frontFile} filter={filter} />
    </main>
  )
}
