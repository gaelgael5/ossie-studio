import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { PageHeader, PageMain } from '../components/PageHeader'

// Page « À propos » (Gael, 07/12/2026) : la branche et le commit qui ont produit l'image
// Docker du serveur, la date et l'heure de sa construction, et le lien du dépôt GitHub.
// Les valeurs sont écrites dans l'image au build (CI, dev-deploy.sh) ; vides hors image
// (développement local), la page le dit. Publique, comme la page Licences.

/** Longueur du commit abrégé, comme GitHub l'affiche. */
const SHORT_SHA = 7

export function formatBuildDate(iso: string, language: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return date.toLocaleString(language, { dateStyle: 'long', timeStyle: 'medium' })
}

export function AboutPage() {
  const { t, i18n } = useTranslation()
  const about = useQuery({ queryKey: ['about'], queryFn: api.getAbout })
  const data = about.data
  const unknown = <span className="muted">{t('aboutUnknown')}</span>
  return (
    <PageMain>
      <PageHeader title={t('aboutTitle')} subtitle={t('aboutSubtitle')} />
      {about.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {about.isError ? <p className="text-danger">{t('aboutError')}</p> : null}
      {data ? (
        <div className="panel">
          <dl className="about-list">
            <dt>{t('aboutBranch')}</dt>
            <dd>{data.branch ? <code>{data.branch}</code> : unknown}</dd>
            <dt>{t('aboutCommit')}</dt>
            <dd>
              {data.commit ? (
                <a
                  href={`${data.repository_url}/commit/${data.commit}`}
                  target="_blank"
                  rel="noreferrer"
                  title={data.commit}
                >
                  <code>{data.commit.slice(0, SHORT_SHA)}</code>
                </a>
              ) : (
                unknown
              )}
            </dd>
            <dt>{t('aboutBuiltAt')}</dt>
            <dd>{data.built_at ? formatBuildDate(data.built_at, i18n.language) : unknown}</dd>
            <dt>{t('aboutRepository')}</dt>
            <dd>
              <a href={data.repository_url} target="_blank" rel="noreferrer">
                {t('aboutRepositoryLink')}
              </a>
            </dd>
          </dl>
          {!data.commit ? <p className="muted small">{t('aboutLocalBuild')}</p> : null}
        </div>
      ) : null}
    </PageMain>
  )
}
