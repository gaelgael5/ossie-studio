import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { KindGenre, KindRow } from '../apiClient'

// Droits par type dans un profil (ticket e33f145d) : une grille par genre, lignes = types
// (objets, relations de la cartographie ; d'autres genres au ticket 6aee9bd6), colonnes =
// actions du genre, venues du serveur (jamais codées ici). Une ligne « non réglée » suit
// les capacités du profil (cases grisées, montrant ce qu'elles donnent) ; « réglée », elle
// dit exactement ce qui est permis sur ce type. Un réglage dont le type n'existe plus dans
// aucun espace est signalé orphelin : ignoré par le serveur, retirable ici.

export type KindRightsValue = Record<string, string[]>

export function ProfileKindRights({
  value,
  capabilities,
  onChange,
}: {
  value: KindRightsValue
  /** Les capacités cochées du profil : ce que suit une ligne non réglée. */
  capabilities: Set<string>
  onChange: (next: KindRightsValue) => void
}) {
  const { t } = useTranslation()
  const kinds = useQuery({ queryKey: ['profile-kinds'], queryFn: api.listProfileKinds })
  const genres = kinds.data?.genres ?? []
  const known = new Set(genres.flatMap((g) => g.kinds.map((k) => k.kind)))
  const orphans = Object.keys(value).filter((kind) => !known.has(kind))

  const set = (kind: string, actions: string[] | null) => {
    const next = { ...value }
    if (actions === null) delete next[kind]
    else next[kind] = actions
    onChange(next)
  }
  // Le repli d'une ligne : le sien s'il diffère de celui du genre (diagramme de classes,
  // `curation:write`, ticket 6aee9bd6), sinon celui du genre.
  const fallbackOf = (genre: KindGenre, row: KindRow) => {
    const fallback = row.fallback ?? genre.fallback
    return genre.actions.filter((a) => capabilities.has(fallback[a] ?? ''))
  }

  return (
    <section className="stack" aria-label={t('kindRightsHeading')}>
      <h3 className="panel-title">{t('kindRightsHeading')}</h3>
      <p className="info-note small">{t('kindRightsIntro')}</p>
      {kinds.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {genres.map((genre) => (
        <fieldset key={genre.genre} className="fieldset">
          <legend>{t(`kindGenre.${genre.genre}`, { defaultValue: genre.genre })}</legend>
          {genre.kinds.length === 0 ? (
            <p className="muted small">{t('kindRightsNoType')}</p>
          ) : (
            <div className="table-wrap">
              <table className="table" aria-label={t(`kindGenre.${genre.genre}`, { defaultValue: genre.genre })}>
                <thead>
                  <tr>
                    <th>{t('kindRightsColType')}</th>
                    <th>{t('kindRightsColSet')}</th>
                    {genre.actions.map((action) => (
                      <th key={action}>{t(`kindAction.${action}`, { defaultValue: action })}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {genre.kinds.map((row) => (
                    <KindLine
                      key={row.kind}
                      row={row}
                      genre={genre}
                      actions={value[row.kind] ?? null}
                      fallback={fallbackOf(genre, row)}
                      onChange={(actions) => set(row.kind, actions)}
                    />
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </fieldset>
      ))}
      {orphans.length > 0 ? (
        <div className="stack" role="note">
          <p className="muted small">{t('kindRightsOrphans')}</p>
          <ul>
            {orphans.map((kind) => (
              <li key={kind}>
                <span className="mono">{kind}</span>{' '}
                <button type="button" className="btn btn-sm" onClick={() => set(kind, null)}>
                  {t('kindRightsOrphanRemove')}
                </button>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  )
}

function KindLine({
  row,
  genre,
  actions,
  fallback,
  onChange,
}: {
  row: KindRow
  genre: KindGenre
  /** null : ligne non réglée (suit les capacités). */
  actions: string[] | null
  fallback: string[]
  onChange: (actions: string[] | null) => void
}) {
  const { t } = useTranslation()
  // Une action sans geste pour cette ligne (diagramme de classes : seule la mise en page
  // s'écrit) n'est ni cochable ni gardée dans le réglage.
  const applicable = new Set(row.actions ?? genre.actions)
  const shown = (actions ?? fallback).filter((a) => applicable.has(a))
  const toggle = (action: string) => {
    const current = new Set(actions ?? [])
    if (current.has(action)) current.delete(action)
    else current.add(action)
    onChange(genre.actions.filter((a) => current.has(a) && applicable.has(a)))
  }
  // Libellé traduit des lignes connues (`kindRow.<clé>`), sinon celui du serveur : un type
  // de diagramme enregistré plus tard s'affiche sans toucher à cet écran.
  // `:` est le séparateur d'espace de noms d'i18next : la clé l'écrit en `.`.
  const label = t(`kindRow.${row.kind.replace(':', '.')}`, { defaultValue: row.label })
  return (
    <tr>
      <td>
        {label} <span className="mono muted small">{row.kind.split(':').slice(1).join(':')}</span>
        {row.spaces.length > 0 ? <div className="muted small">{row.spaces.join(', ')}</div> : null}
      </td>
      <td>
        <input
          type="checkbox"
          aria-label={t('kindRightsSetAria', { type: label })}
          checked={actions !== null}
          // Régler une ligne part de ce que donnent les capacités : rien ne change tant
          // qu'on ne décoche ou ne coche pas une action.
          onChange={() => onChange(actions === null ? fallback.filter((a) => applicable.has(a)) : null)}
        />
      </td>
      {genre.actions.map((action) => (
        <td key={action}>
          {!applicable.has(action) ? (
            <span className="muted" title={t('kindRightsNotApplicable')}>
              —
            </span>
          ) : (
            <input
              type="checkbox"
              aria-label={t('kindRightsActionAria', { type: label, action: t(`kindAction.${action}`, { defaultValue: action }) })}
              checked={shown.includes(action)}
              disabled={actions === null}
              title={actions === null ? t('kindRightsInherited') : undefined}
              onChange={() => toggle(action)}
            />
          )}
        </td>
      ))}
    </tr>
  )
}
