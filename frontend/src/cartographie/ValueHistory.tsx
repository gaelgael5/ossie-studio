import { type CSSProperties, type ReactNode, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useInfiniteQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { CartoRef, HistoryEntry, ValueChange } from '../apiClient'
import { errorMessages } from '../errors'
import { relativeDate } from '../format'
import { IconButton } from '../components/IconButton'
import type { Schema } from '../propertyGrid/controls'
import { CompactValue, type PropertySettings } from '../propertyGrid/valueKinds'

// L'historique des valeurs d'un objet (epic « Property grid - Historique des valeurs
// (Git) »), lu sur la route du ticket 173425d1 : les changements par commit publié, et
// en tête ce que le brouillon change encore (« non commitée »). Gael (01/12/2026) : deux
// affichages — par propriété (horloge sur la ligne, ticket 81d9e8be) et par fiche (bloc
// « Historique », ticket be3eddbc). L'auteur est celui du commit.

/** L'objet dont on lit l'historique. */
export interface HistorySource {
  spaceId: string
  branchId: string
  ref: CartoRef
}

/** Les entrées d'historique, page par page (route paginée), chargées seulement quand
 *  `enabled`. */
export function useHistory(source: HistorySource, propriete: string | null, enabled: boolean) {
  return useInfiniteQuery({
    queryKey: ['carto-object-history', source.spaceId, source.branchId, source.ref, propriete],
    queryFn: ({ pageParam }) =>
      api.getCartoObjectHistory(source.spaceId, source.branchId, source.ref, { propriete: propriete ?? undefined, curseur: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (last) => last.suivant ?? undefined,
    enabled,
  })
}

/** Quand : « il y a 2 jours », la date exacte en infobulle ; « Non commitée » pour le
 *  brouillon. */
export function HistoryWhen({ entry }: { entry: HistoryEntry }) {
  const { t, i18n } = useTranslation()
  if (entry.non_commitee) return <span className="carto-history-uncommitted">{t('cartoHistoryUncommitted')}</span>
  const shown = entry.date ? relativeDate(entry.date, i18n.language) : null
  return (
    <time dateTime={entry.date} title={shown?.exact ?? entry.date}>
      {shown?.text ?? entry.date}
    </time>
  )
}

/** Une valeur de l'historique, rendue comme dans la grille (badge, jauge, lien… si un
 *  contrôle est réglé) quand c'est la propriété elle-même, sinon en texte ; absente :
 *  « — ». */
export function HistoryValue({ value, schema, settings }: { value: unknown; schema?: Schema; settings?: PropertySettings }) {
  if (value === undefined || value === null || value === '') return <span className="muted">{'—'}</span>
  if (schema) return <CompactValue schema={schema} value={value} settings={settings} />
  return <span>{typeof value === 'object' ? JSON.stringify(value) : String(value)}</span>
}

/** « ancienne → nouvelle ». */
export function ChangeValues({ change, schema, settings }: { change: ValueChange; schema?: Schema; settings?: PropertySettings }) {
  return (
    <span className="carto-history-values">
      <HistoryValue value={change.avant} schema={schema} settings={settings} />
      <span>{' → '}</span>
      <HistoryValue value={change.apres} schema={schema} settings={settings} />
    </span>
  )
}

const PAGE = 10
const POPOVER_WIDTH = 360

/** L'horloge d'une ligne de propriété et la fenêtre de ses changements (ticket
 *  81d9e8be) : rien n'est demandé au serveur avant le clic ; 10 entrées, puis « Voir
 *  plus » ; Échap ou un clic hors de la fenêtre la ferme. */
export function PropertyHistoryButton({
  source,
  name,
  label,
  schema,
  settings,
}: {
  source: HistorySource
  name: string
  label: string
  schema?: Schema
  settings?: PropertySettings
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [shown, setShown] = useState(PAGE)
  const [style, setStyle] = useState<CSSProperties>({})
  const anchor = useRef<HTMLSpanElement>(null)
  const popover = useRef<HTMLDivElement>(null)
  const history = useHistory(source, name, open)
  const entries = history.data?.pages.flatMap((p) => p.entrees) ?? []
  useLayoutEffect(() => {
    if (!open || !anchor.current) return
    const rect = anchor.current.getBoundingClientRect()
    const left = Math.max(8, Math.min(rect.right - POPOVER_WIDTH, window.innerWidth - POPOVER_WIDTH - 8))
    setStyle({ top: rect.bottom + 4, left, width: POPOVER_WIDTH })
  }, [open])
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        setOpen(false)
        anchor.current?.querySelector('button')?.focus()
      }
    }
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node
      if (!popover.current?.contains(target) && !anchor.current?.contains(target)) setOpen(false)
    }
    document.addEventListener('keydown', onKey, true)
    document.addEventListener('mousedown', onDown)
    return () => {
      document.removeEventListener('keydown', onKey, true)
      document.removeEventListener('mousedown', onDown)
    }
  }, [open])
  const more = () => {
    const next = shown + PAGE
    setShown(next)
    if (next > entries.length && history.hasNextPage) void history.fetchNextPage()
  }
  const title = t('cartoHistoryOf', { name: label })
  return (
    <span ref={anchor} className="carto-history-anchor">
      <IconButton
        icon="history"
        label={title}
        aria-expanded={open}
        onClick={(e) => {
          e.stopPropagation()
          setShown(PAGE)
          setOpen((o) => !o)
        }}
      />
      {open
        ? createPortal(
            <div ref={popover} role="dialog" aria-label={title} className="panel carto-history-popover" style={style}>
              <p className="carto-history-title">{title}</p>
              {history.isPending ? <p className="muted small">{t('loading')}</p> : null}
              {history.error ? <p className="text-danger small">{errorMessages(t, history.error).join(' ')}</p> : null}
              {history.data && entries.length === 0 ? <p className="muted small">{t('cartoHistoryEmpty')}</p> : null}
              {entries.length > 0 ? (
                <ul className="carto-history-list">
                  {entries.slice(0, shown).map((entry, i) => (
                    <li key={entry.commit ?? `pending-${i}`}>
                      <EntryLine entry={entry}>
                        {entry.changements.map((change) => (
                          <span key={change.chemin} className="carto-history-change">
                            {change.chemin !== name ? <span className="mono small">{`${change.chemin.slice(name.length + 1)} : `}</span> : null}
                            <ChangeValues change={change} schema={change.chemin === name ? schema : undefined} settings={change.chemin === name ? settings : undefined} />
                          </span>
                        ))}
                      </EntryLine>
                    </li>
                  ))}
                </ul>
              ) : null}
              {entries.length > shown || history.hasNextPage ? (
                <button type="button" className="btn btn-sm" disabled={history.isFetchingNextPage} onClick={more}>
                  {t('cartoHistoryMore')}
                </button>
              ) : null}
            </div>,
            document.body,
          )
        : null}
    </span>
  )
}

/** « il y a 2 jours · Alice · … ». */
function EntryLine({ entry, children }: { entry: HistoryEntry; children: ReactNode }) {
  return (
    <span className="carto-history-line">
      <HistoryWhen entry={entry} />
      {entry.auteur ? (
        <>
          <span aria-hidden="true">{' · '}</span>
          <span className="carto-history-author">{entry.auteur}</span>
        </>
      ) : null}
      <span aria-hidden="true">{' · '}</span>
      {children}
    </span>
  )
}
