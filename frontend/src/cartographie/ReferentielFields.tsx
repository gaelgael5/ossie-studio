import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'
import { api } from '../apiClient'
import type { CartoDisplay, CartoLinkChoices, CartoObjectReferentielLink } from '../apiClient'
import type { Props } from './FoldedProperties'
import { cartoObjectPath } from './ObjectsTab'
import { ValueIcon, displayOf } from './ValueDisplay'
import { DisplayValue, displaySettingsOf } from '../propertyGrid/display'

// Les propriétés liées à un référentiel sur la fiche d'un objet (ticket 43478978) :
// une liste des valeurs du référentiel (une clé composée se choisit d'un coup),
// l'état de la valeur enregistrée et le lien vers elle dans le référentiel. Une
// valeur absente reste affichée telle quelle, marquée : la garder est permis (elle
// est signalée), en saisir une nouvelle absente est refusé par le serveur.

type Link_ = CartoLinkChoices['links'][number]

export function useLinkChoices(spaceId: string, branchId: string, typeSlug: string) {
  return useQuery({
    queryKey: ['carto-link-choices', spaceId, branchId, typeSlug],
    queryFn: () => api.getCartoLinkChoices(spaceId, branchId, typeSlug),
    enabled: Boolean(typeSlug),
  })
}

/** Les propriétés du type que portent des liens (affichées ici, pas dans la liste). */
export function linkedProperties(choices: CartoLinkChoices | undefined): Set<string> {
  return new Set((choices?.links ?? []).flatMap((l) => l.properties))
}

function same(a: unknown, b: unknown): boolean {
  return a === b || (a !== undefined && a !== null && b !== undefined && b !== null && String(a) === String(b))
}

function blank(v: unknown): boolean {
  return v === undefined || v === null || v === ''
}

function selected(link: Link_, values: Props): number | 'absent' | '' {
  if (link.properties.every((p) => blank(values[p]))) return ''
  const index = link.choices.findIndex((c) => link.properties.every((p) => same(values[p], c.value[p])))
  return index >= 0 ? index : 'absent'
}

function currentLabel(link: Link_, values: Props): string {
  return link.properties.map((p) => (blank(values[p]) ? '' : String(values[p]))).join('+')
}

export function ReferentielFields({
  choices,
  values,
  saved,
  detailLinks,
  readOnly,
  onChange,
  display,
  settings,
}: {
  choices: CartoLinkChoices | undefined
  values: Props
  saved: Props
  detailLinks: CartoObjectReferentielLink[]
  readOnly: boolean
  onChange: (next: Props) => void
  /** Affichage par valeur du type (ticket 65cacaec) : l'icône en couleur devant la valeur. */
  display?: CartoDisplay
  /** Réglages d'affichage des propriétés du type : le rendu réglé (badge…, ticket 6baab99c). */
  settings?: Record<string, Record<string, unknown>>
}) {
  const { t } = useTranslation()
  const links = choices?.links ?? []
  if (links.length === 0) return null
  return (
    <div className="stack carto-ref-fields" aria-label={t('cartoRefValue')}>
      <div className="carto-detail-title">{t('cartoRefValue')}</div>
      {links.map((link) => {
        const choice = selected(link, values)
        const unchanged = link.properties.every((p) => same(values[p], saved[p]) || (blank(values[p]) && blank(saved[p])))
        const status = unchanged ? detailLinks.find((d) => d.referentiel === link.referentiel)?.status : undefined
        const first = link.properties.map((p) => values[p]).find((v) => !blank(v))
        // Une icône seulement pour un lien à clé simple dont la valeur est connue.
        const shown = link.properties.length === 1 && choice !== 'absent' ? displayOf(display, link.properties[0], first) : null
        // Un rendu en badge réglé pour la propriété (clé simple) : il remplace l'icône.
        const affichage = link.properties.length === 1 ? displaySettingsOf(settings?.[link.properties[0]]) : null
        const rendered = affichage && affichage.rendu && affichage.rendu !== 'icone_texte' ? affichage : null
        // Ticket 16802124 : en lecture, le label du référentiel (`x-label`) à la place de la
        // clé ; seulement s'il a un label, sinon tout reste comme avant (critère 4). Pris
        // dans les choix : au-delà de la limite des choix (tronqués), la clé s'affiche.
        const picked = typeof choice === 'number' ? link.choices[choice] : undefined
        const shownLabel = link.labelled && picked ? picked.label : undefined
        const id = `carto-ref-${link.referentiel}-${link.properties.join('-')}`
        return (
          <div key={id} className="field">
            <label className="field-label" htmlFor={id}>
              {link.properties.join(' + ')}
              {link.kind ? <span className="muted small"> · {link.title ?? link.referentiel}</span> : null}
            </label>
            {/* Ticket 65cacaec (Gael : « L'affichage est double ») : en lecture, la valeur
                avec son icône remplace la liste ; en édition, l'icône se met devant la liste. */}
            {readOnly && rendered && !blank(first) && choice !== 'absent' ? (
              // Ticket 6baab99c : le rendu réglé (badge, icône dans un badge).
              <span data-testid={`carto-value-display-${link.properties[0]}`}>
                <DisplayValue schema={{ type: 'string' }} value={first} display={rendered} shownLabel={shownLabel} />
              </span>
            ) : shown && readOnly ? (
              <span className="carto-value-shown" data-testid={`carto-value-icon-${link.properties[0]}`}>
                <ValueIcon svg={shown.svg} color={shown.color} label={shown.label} />
                <span>{shownLabel ?? String(first)}</span>
              </span>
            ) : (
              <div className="carto-value-select">
                {shown ? (
                  <span data-testid={`carto-value-icon-${link.properties[0]}`}>
                    <ValueIcon svg={shown.svg} color={shown.color} label={shown.label} />
                  </span>
                ) : null}
              <select
                id={id}
                className="select"
                value={String(choice)}
                disabled={readOnly}
                onChange={(e) => {
                  const next: Props = { ...values }
                  if (e.target.value === '') {
                    for (const p of link.properties) delete next[p]
                  } else if (e.target.value !== 'absent') {
                    const picked = link.choices[Number(e.target.value)]
                    for (const p of link.properties) next[p] = picked.value[p]
                  }
                  onChange(next)
                }}
              >
                <option value="">{t('cartoRefChoose')}</option>
                {choice === 'absent' ? (
                  <option value="absent">{t('cartoRefAbsentOption', { value: currentLabel(link, values) })}</option>
                ) : null}
                {link.choices.map((c, i) => (
                  // Le rang dans la clé React : deux labels identiques sont permis (la clé en
                  // indice les distingue, ticket 16802124).
                  <option key={`${i}-${c.label}`} value={String(i)}>
                    {c.hint ? `${c.label} — ${c.hint}` : c.label}
                  </option>
                ))}
              </select>
              </div>
            )}
            {link.truncated ? <span className="field-hint">{t('cartoRefTruncated', { count: link.choices.length })}</span> : null}
            {choice === 'absent' ? (
              <span className="field-error">{t(link.kind ? 'cartoConstraintValueAbsent' : 'cartoRefValueStatus_absent')}</span>
            ) : status && status !== 'empty' ? (
              <span className={status === 'found' ? 'field-hint' : 'field-error'}>{t(`cartoRefValueStatus_${status}`)}</span>
            ) : null}
            {/* Le lien suit la cible : la valeur dans son référentiel, l'objet visé (ticket
                1a0b1abb) ; un dataset de domaine n'a pas de page à lui. */}
            {!blank(first) && choice !== 'absent' && link.kind === undefined ? (
              <Link
                className="small"
                to={`/referentiels/${encodeURIComponent(link.referentiel)}?valeur=${encodeURIComponent(String(first))}`}
              >
                {t('cartoRefValueSee')}
              </Link>
            ) : null}
            {!blank(first) && choice !== 'absent' && link.kind === 'type' ? (
              <Link className="small" to={cartoObjectPath(`${link.referentiel}/${String(first)}`)}>
                {t('cartoConstraintObjectSee')}
              </Link>
            ) : null}
          </div>
        )
      })}
    </div>
  )
}
