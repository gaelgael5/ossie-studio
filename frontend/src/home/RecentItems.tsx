import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { KindIcon, kindOf } from '../search/SearchPanel'
import { recentMeta, useRecents, useRememberRecent } from '../search/recents'

/** Les derniers éléments ouverts dans l'espace : la liste même de la recherche globale. */
export function RecentItems({ spaceId }: { spaceId: string }) {
  const { t } = useTranslation()
  const recents = useRecents(spaceId)
  const remember = useRememberRecent(spaceId)
  if (recents === null) return null
  return (
    <section className="panel stack" aria-labelledby="home-recent-title">
      <h2 className="home-title" id="home-recent-title">
        {t('homeRecentTitle')}
      </h2>
      {recents.length === 0 ? (
        <p className="muted">{t('homeRecentEmpty')}</p>
      ) : (
        <ul className="list-plain">
          {recents.map((recent) => (
            <li key={recent.url}>
              <Link className="home-recent" to={recent.url} onClick={() => remember(recent)}>
                <KindIcon kind={recent.kind === 'page' ? 'page' : kindOf(recent.documentType)} />
                <span className="gs-row-text">
                  <span className="home-recent-name">{recent.name}</span>
                  <span className="home-recent-meta">{recentMeta(t, recent)}</span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
