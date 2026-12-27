import { useEffect, useMemo, useState } from 'react'
import type { SetStateAction } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { CartoGabarit, CartoGabaritCase, CartoGabaritTree } from '../apiClient'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { EditsChangedElsewhere } from '../components/EditsChangedElsewhere'
import { errorMessages } from '../errors'
import { sameFormValue, useFormEdits } from '../formEdits'
import { useUnsaved } from '../referentiels/unsaved'
import { FichesCheck } from './FichesCheck'

// Onglet « Producteurs de contenu » de la page d'un type (epic bc81f597, ticket 28c8d16b).
// Gael : « nouvel onglet (producteurs de contenu) dans lequel on peut ajouter un
// [gabarit], ensuite on voit l'arbre complet des relations possibles, et l'utilisateur
// peut décocher des items. » « Les titres sont calculés avec le nom de la relation mais
// éditables. »
//
// La liste des gabarits du type, puis le réglage de celui qui est choisi : l'arbre du type
// (calculé par le serveur), entièrement coché à la création, où l'on décoche et retitre ;
// à côté, l'aperçu de la fiche d'un objet choisi, recalculé par le serveur à chaque
// changement (le texte rendu est celui que la publication écrira). On enregistre ce qui
// est décoché, jamais ce qui est coché : un élément ajouté plus tard au type entre dans les
// fiches tout seul. Ce qui est apparu depuis le dernier réglage d'un gabarit (absent de
// son `vus`, rangé par le serveur) est signalé comme nouveau. Enregistrement propre à
// l'onglet, inscrit au registre des modifications non enregistrées de la page.

export const GABARITS_EDITOR_ID = 'carto-gabarits'

// Mêmes règles que le serveur (`cartographie/gabarits.py`) ; il refait la vérification.
const SLUG = /^[a-z0-9]+(?:-[a-z0-9]+)*$/
const SLUG_MAX = 64
const MAX_TITLE = 80
// L'aperçu attend une courte pause dans la saisie d'un titre avant de partir.
const PREVIEW_DELAY = 300
// Le plafond de lignes d'une section de relation (Gael, 11/12/2026) : 200 par défaut,
// réglable dans chaque gabarit ; au-delà, la fiche dit combien de liens ne sont pas affichés.
const DEFAULT_CAP = 200
const MIN_CAP = 1

type Direction = 'sortantes' | 'entrantes'

const sameCase = (a: CartoGabaritCase, b: CartoGabaritCase) => a.relation === b.relation && a.sens === b.sens

/** Le refus d'un nom saisi, comme le serveur le rendrait (code et paramètres). */
export function nameRefusal(name: string, taken: string[]): { code: string; args: Record<string, unknown> } | null {
  const rank = taken.length + 1
  if (!name) return { code: 'carto_gabarit_name_empty', args: { rank } }
  if (name.includes('.')) return { code: 'carto_gabarit_name_dot', args: { rank, name } }
  if (name.length > SLUG_MAX || !SLUG.test(name)) return { code: 'carto_gabarit_name_invalid', args: { rank, name } }
  if (taken.includes(name)) return { code: 'carto_gabarit_name_taken', args: { rank, name } }
  return null
}

/** Le refus du plafond saisi pour le gabarit de rang `rank`, comme le serveur le rendrait ;
 * absent, c'est le plafond par défaut. */
export function capRefusal(gabarit: CartoGabarit, rank: number): { code: string; args: Record<string, unknown> } | null {
  const cap = gabarit.plafond_par_section
  if (cap === undefined || (Number.isInteger(cap) && cap >= MIN_CAP)) return null
  return { code: 'carto_gabarit_cap_invalid', args: { rank, name: gabarit.nom, min: MIN_CAP } }
}

/** Le réglage d'un gabarit tel qu'il part au serveur : sans `vus` (rangé par le serveur),
 * sans liste vide, sans titre vide, sans le plafond par défaut. */
export function settingOf(gabarit: CartoGabarit): CartoGabarit {
  const out: CartoGabarit = { nom: gabarit.nom }
  if (gabarit.proprietes_decochees?.length) out.proprietes_decochees = gabarit.proprietes_decochees
  if (gabarit.relations_decochees?.length) out.relations_decochees = gabarit.relations_decochees
  const titres = (gabarit.titres ?? []).filter((t) => t.titre.trim())
  if (titres.length) out.titres = titres
  const cap = gabarit.plafond_par_section
  if (cap !== undefined && cap !== DEFAULT_CAP) out.plafond_par_section = cap
  // Une case dont toutes les propriétés de relation ont été recochées ne part pas : le serveur
  // n'enregistre que ce qui est décoché (ticket 6991e1d8).
  const relationProperties = (gabarit.proprietes_relation_decochees ?? []).filter((r) => r.proprietes.length)
  if (relationProperties.length) out.proprietes_relation_decochees = relationProperties
  return out
}

/** Les propriétés de relation décochées pour une case (ticket 6991e1d8). */
function uncheckedOf(gabarit: CartoGabarit, c: CartoGabaritCase): string[] {
  return gabarit.proprietes_relation_decochees?.find((r) => sameCase(r, c))?.proprietes ?? []
}

/** Le gabarit avec la propriété `name` de la relation de la case `c` cochée ou décochée ;
 * l'entrée de la case garde sa place dans la liste. */
export function toggleRelationProperty(gabarit: CartoGabarit, c: CartoGabaritCase, name: string, checked: boolean): CartoGabarit {
  const list = gabarit.proprietes_relation_decochees ?? []
  const before = uncheckedOf(gabarit, c)
  const proprietes = checked ? before.filter((p) => p !== name) : [...before.filter((p) => p !== name), name]
  const entry = { relation: c.relation, sens: c.sens, proprietes }
  const exists = list.some((r) => sameCase(r, c))
  return {
    ...gabarit,
    proprietes_relation_decochees: exists ? list.map((r) => (sameCase(r, c) ? entry : r)) : [...list, entry],
  }
}

function useDebounced<T>(value: T, delay: number): T {
  const [current, setCurrent] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setCurrent(value), delay)
    return () => clearTimeout(timer)
  }, [value, delay])
  return current
}

export function TypeProducers({
  spaceId,
  branchId,
  slug,
  typeTitle,
  readOnly,
}: {
  spaceId: string
  branchId: string
  slug: string
  typeTitle: string
  readOnly: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const loaded = useQuery({
    queryKey: ['carto-gabarits', spaceId, branchId, slug],
    queryFn: () => api.getCartoGabarits(spaceId, branchId, slug),
  })
  const saved = useMemo(() => loaded.data?.gabarits ?? [], [loaded.data])
  const tree = loaded.data?.arbre ?? null
  // Les gabarits en cours sont gardés à part de la lecture (`useFormEdits`, cause B du ticket
  // a4bc300a) : une relecture ne les remplace plus ; s'ils ont changé ailleurs pendant qu'on
  // les règle, l'avis de la page d'un type le dit.
  const read = useMemo(() => ({ rows: saved }), [saved])
  const form = useFormEdits(read)
  const rows = form.values.rows
  const setRows = (next: SetStateAction<CartoGabarit[]>) => form.set('rows', next)
  const [selected, setSelected] = useState<string | null>(null)
  const current = rows.find((g) => g.nom === selected) ?? rows[0] ?? null
  const dirty = JSON.stringify(rows.map(settingOf)) !== JSON.stringify(saved.map(settingOf))
  // Un plafond refusé ne s'enregistre pas (le serveur le refuserait aussi).
  const invalid = rows.some((g, index) => capRefusal(g, index + 1) !== null)
  const save = useMutation({
    mutationFn: async () => {
      const sent = form.sending()
      const answer = await api.saveCartoGabarits(spaceId, branchId, slug, (sent.rows ?? saved).map(settingOf))
      return { answer, sent }
    },
    onSuccess: async ({ answer, sent }) => {
      queryClient.setQueryData(['carto-gabarits', spaceId, branchId, slug], { gabarits: answer.gabarits, arbre: answer.arbre })
      form.settle(sent)
      await Promise.all([['draft'], ['draftChanges']].map((queryKey) => queryClient.invalidateQueries({ queryKey })))
    },
  })
  const discard = form.discard
  // Comparés sous leur forme enregistrée (sans `vus`, rangé par le serveur) : la relecture de
  // ce qu'on vient d'envoyer ne passe pas pour une écriture faite ailleurs.
  const changedElsewhere =
    form.edited('rows') && !sameFormValue(form.base('rows').map(settingOf), saved.map(settingOf))
  useUnsaved(
    GABARITS_EDITOR_ID,
    { label: t('cartoGabaritsUnsavedLabel', { type: typeTitle }), dirty: !readOnly && dirty, saveable: !invalid },
    () => save.mutateAsync(),
    discard,
  )
  const update = (next: CartoGabarit) => setRows((list) => list.map((g) => (g.nom === next.nom ? next : g)))
  return (
    <section className="panel stack carto-gabarits" aria-label={t('cartoGabaritsTitle')}>
      <div className="carto-detail-title">{t('cartoGabaritsTitle')}</div>
      <p className="muted small">{t('cartoGabaritsHint')}</p>
      <EditsChangedElsewhere
        show={changedElsewhere && !readOnly && !save.isPending}
        message={t('cartoTypeChangedElsewhere')}
        onReload={discard}
      />
      <ErrorList messages={loaded.error ? errorMessages(t, loaded.error) : []} />
      {loaded.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {loaded.data && rows.length === 0 ? <p className="empty-note">{t('cartoGabaritsNone')}</p> : null}
      {rows.length > 0 ? (
        <ul className="row carto-gabarits-list" role="tablist" aria-label={t('cartoGabaritsListLabel')}>
          {rows.map((g) => (
            <li key={g.nom}>
              <button
                type="button"
                role="tab"
                aria-selected={current?.nom === g.nom}
                className={`btn btn-sm${current?.nom === g.nom ? ' btn-primary' : ''}`}
                onClick={() => setSelected(g.nom)}
              >
                {g.nom}
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      {!readOnly && loaded.data ? (
        <AddGabarit
          taken={rows.map((g) => g.nom)}
          onAdd={(nom) => {
            setRows((list) => [...list, { nom }])
            setSelected(nom)
          }}
        />
      ) : null}
      {current && tree ? (
        <GabaritEditor
          key={current.nom}
          spaceId={spaceId}
          branchId={branchId}
          slug={slug}
          gabarit={current}
          rank={rows.indexOf(current) + 1}
          tree={tree}
          readOnly={readOnly}
          onChange={update}
          onRemove={() => {
            setRows((list) => list.filter((g) => g.nom !== current.nom))
            setSelected(null)
          }}
        />
      ) : null}
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      {!readOnly && loaded.data ? (
        <div className="row">
          <BusyButton
            type="button"
            className="btn btn-primary btn-sm"
            busy={save.isPending}
            busyText={t('cartoLabelsSaveBusy')}
            disabled={!dirty || invalid}
            onClick={() => save.mutate()}
          >
            {t('cartoGabaritsSave')}
          </BusyButton>
          {dirty ? (
            <button type="button" className="btn btn-sm" onClick={discard}>
              {t('cancel')}
            </button>
          ) : null}
        </div>
      ) : null}
      {/* Les fiches de ce type sur la branche publiée (ticket 79eb7c44). */}
      {loaded.data ? <FichesCheck spaceId={spaceId} branchId={branchId} typeSlug={slug} readOnly={readOnly} /> : null}
    </section>
  )
}

function AddGabarit({ taken, onAdd }: { taken: string[]; onAdd: (name: string) => void }) {
  const { t } = useTranslation()
  const [name, setName] = useState<string | null>(null)
  const [refusal, setRefusal] = useState<string | null>(null)
  if (name === null) {
    return (
      <div className="row">
        <button type="button" className="btn btn-sm" onClick={() => setName('')}>
          {t('cartoGabaritAdd')}
        </button>
      </div>
    )
  }
  const submit = () => {
    const value = name.trim()
    const refused = nameRefusal(value, taken)
    if (refused) {
      setRefusal(t(`errors.${refused.code}`, refused.args))
      return
    }
    onAdd(value)
    setName(null)
    setRefusal(null)
  }
  return (
    <form
      className="stack carto-gabarit-add"
      onSubmit={(e) => {
        e.preventDefault()
        submit()
      }}
    >
      <div className="row">
        <label className="row" htmlFor="carto-gabarit-name">
          {t('cartoGabaritName')}
        </label>
        <input
          id="carto-gabarit-name"
          className="input"
          autoFocus
          placeholder={t('cartoGabaritNamePlaceholder')}
          maxLength={SLUG_MAX * 2}
          value={name}
          aria-invalid={refusal !== null}
          aria-describedby={refusal ? 'carto-gabarit-name-refusal' : undefined}
          onChange={(e) => {
            setName(e.target.value)
            setRefusal(null)
          }}
        />
        <button type="submit" className="btn btn-primary btn-sm">
          {t('cartoGabaritAddConfirm')}
        </button>
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => {
            setName(null)
            setRefusal(null)
          }}
        >
          {t('cancel')}
        </button>
      </div>
      {refusal ? (
        <p id="carto-gabarit-name-refusal" className="small text-danger" role="alert">
          {refusal}
        </p>
      ) : null}
    </form>
  )
}

function GabaritEditor({
  spaceId,
  branchId,
  slug,
  gabarit,
  rank,
  tree,
  readOnly,
  onChange,
  onRemove,
}: {
  spaceId: string
  branchId: string
  slug: string
  gabarit: CartoGabarit
  rank: number
  tree: CartoGabaritTree
  readOnly: boolean
  onChange: (next: CartoGabarit) => void
  onRemove: () => void
}) {
  const { t } = useTranslation()
  const [confirming, setConfirming] = useState(false)
  const unchecked = gabarit.proprietes_decochees ?? []
  const uncheckedCases = gabarit.relations_decochees ?? []
  const titles = gabarit.titres ?? []
  const seen = gabarit.vus
  const isNewProperty = (name: string) => seen !== undefined && !seen.proprietes.includes(name)
  const isNewCase = (c: CartoGabaritCase) => seen !== undefined && !seen.relations.some((s) => sameCase(s, c))
  // Ticket 6991e1d8 : une propriété de relation absente de `vus` pour sa case est nouvelle ;
  // un `vus` sans la liste (réglé avant ce ticket) n'a jamais montré ces propriétés, elles le
  // sont toutes (même règle que le serveur, `Seen.is_new_relation_property`).
  const isNewRelationProperty = (c: CartoGabaritCase, name: string) =>
    seen !== undefined && !(seen.proprietes_relation ?? []).find((s) => sameCase(s, c))?.proprietes.includes(name)
  const toggleProperty = (name: string, checked: boolean) =>
    onChange({ ...gabarit, proprietes_decochees: checked ? unchecked.filter((p) => p !== name) : [...unchecked, name] })
  const toggleCase = (c: CartoGabaritCase, checked: boolean) =>
    onChange({
      ...gabarit,
      relations_decochees: checked ? uncheckedCases.filter((u) => !sameCase(u, c)) : [...uncheckedCases, { relation: c.relation, sens: c.sens }],
    })
  // Le titre saisi garde sa place dans la liste ; vidé pendant la saisie, il reste (le
  // champ ne se remplit pas sous les doigts) mais ne part pas au serveur (`settingOf`) :
  // c'est le titre calculé qui s'écrit. Retapé tel quel, le titre calculé n'est pas saisi.
  const setTitle = (c: CartoGabaritCase, computed: string, value: string) => {
    const others = titles.filter((x) => !sameCase(x, c))
    if (value === computed) {
      onChange({ ...gabarit, titres: others })
      return
    }
    const entry = { relation: c.relation, sens: c.sens, titre: value }
    const exists = titles.some((x) => sameCase(x, c))
    onChange({ ...gabarit, titres: exists ? titles.map((x) => (sameCase(x, c) ? entry : x)) : [...titles, entry] })
  }
  const resetTitle = (c: CartoGabaritCase) => onChange({ ...gabarit, titres: titles.filter((x) => !sameCase(x, c)) })
  // Les cases groupées par type de relation, dans l'ordre de l'arbre.
  const groups: { relation: string; title: string; cases: CartoGabaritTree['relations'] }[] = []
  for (const c of tree.relations) {
    const last = groups[groups.length - 1]
    if (last && last.relation === c.relation) last.cases.push(c)
    else groups.push({ relation: c.relation, title: c.titre_relation, cases: [c] })
  }
  // Champ vide : le plafond par défaut. Un plafond refusé ne part pas à l'aperçu, qui garde
  // le dernier calcul ; le refus s'affiche sous le champ.
  const setCap = (value: string) => {
    const next = { ...gabarit }
    if (value === '') delete next.plafond_par_section
    else next.plafond_par_section = Number(value)
    onChange(next)
  }
  const capRefused = capRefusal(gabarit, rank)
  const setting = useDebounced(capRefused ? null : JSON.stringify(settingOf(gabarit)), PREVIEW_DELAY)
  return (
    <div className="carto-gabarit-editor">
      <div className="stack carto-gabarit-tree" aria-label={t('cartoGabaritTreeLabel', { name: gabarit.nom })}>
        <div className="row carto-gabarit-head">
          <strong>{gabarit.nom}</strong>
          {!readOnly ? (
            confirming ? (
              <span className="row" role="group" aria-label={t('cartoGabaritRemove', { name: gabarit.nom })}>
                <span className="small">{t('cartoGabaritRemoveConfirm', { name: gabarit.nom })}</span>
                <button type="button" className="btn btn-danger btn-sm" onClick={onRemove}>
                  {t('cartoGabaritRemoveYes')}
                </button>
                <button type="button" className="btn btn-sm" onClick={() => setConfirming(false)}>
                  {t('cancelEdit')}
                </button>
              </span>
            ) : (
              <button type="button" className="btn btn-sm" onClick={() => setConfirming(true)}>
                {t('cartoGabaritRemove', { name: gabarit.nom })}
              </button>
            )
          ) : null}
        </div>
        <div className="stack carto-gabarit-cap">
          <div className="row">
            <label htmlFor="carto-gabarit-cap">{t('cartoGabaritCap')}</label>
            <input
              id="carto-gabarit-cap"
              className="input carto-gabarit-cap-input"
              type="number"
              min={MIN_CAP}
              step={1}
              placeholder={String(DEFAULT_CAP)}
              value={gabarit.plafond_par_section ?? ''}
              disabled={readOnly}
              aria-invalid={capRefused !== null}
              aria-describedby={capRefused ? 'carto-gabarit-cap-refusal' : 'carto-gabarit-cap-hint'}
              onChange={(e) => setCap(e.target.value)}
            />
          </div>
          {capRefused ? (
            <p id="carto-gabarit-cap-refusal" className="small text-danger" role="alert">
              {t(`errors.${capRefused.code}`, capRefused.args)}
            </p>
          ) : (
            <p id="carto-gabarit-cap-hint" className="muted small">
              {t('cartoGabaritCapHint')}
            </p>
          )}
        </div>
        <fieldset className="fieldset carto-gabarit-group">
          <legend>{t('cartoGabaritProperties')}</legend>
          {tree.proprietes.length === 0 ? <p className="muted small">{t('cartoGabaritNoProperty')}</p> : null}
          {tree.proprietes.map((p) => (
            <label key={p.nom} className="row carto-gabarit-item">
              <input
                type="checkbox"
                checked={!unchecked.includes(p.nom)}
                disabled={readOnly}
                onChange={(e) => toggleProperty(p.nom, e.target.checked)}
              />
              <span>{p.libelle}</span>
              {isNewProperty(p.nom) ? <span className="badge carto-badge-new">{t('cartoGabaritNew')}</span> : null}
            </label>
          ))}
        </fieldset>
        {groups.length === 0 ? <p className="muted small">{t('cartoGabaritNoRelation')}</p> : null}
        {groups.map((group) => (
          <fieldset key={group.relation} className="fieldset carto-gabarit-group">
            <legend>{group.title}</legend>
            {group.cases.map((c) => {
              const custom = titles.find((x) => sameCase(x, c))?.titre
              const direction = t(`cartoGabaritDirection_${c.sens as Direction}`)
              const checkboxId = `carto-gabarit-${c.relation}-${c.sens}`
              const caseChecked = !uncheckedCases.some((u) => sameCase(u, c))
              const uncheckedRelation = uncheckedOf(gabarit, c)
              return (
                <div key={c.sens} className="stack carto-gabarit-case">
                  <div className="row carto-gabarit-item">
                    <input
                      id={checkboxId}
                      type="checkbox"
                      checked={caseChecked}
                      disabled={readOnly}
                      onChange={(e) => toggleCase(c, e.target.checked)}
                    />
                    <label htmlFor={checkboxId} className="small muted">
                      {direction}
                    </label>
                    <input
                      className="input carto-gabarit-title"
                      aria-label={t('cartoGabaritTitleOf', { relation: group.title, direction })}
                      maxLength={MAX_TITLE}
                      value={custom ?? c.titre_calcule}
                      disabled={readOnly}
                      onChange={(e) => setTitle(c, c.titre_calcule, e.target.value)}
                    />
                    {custom !== undefined && !readOnly ? (
                      <button type="button" className="btn btn-sm" onClick={() => resetTitle(c)}>
                        {t('cartoGabaritTitleReset')}
                      </button>
                    ) : null}
                    {isNewCase(c) ? <span className="badge carto-badge-new">{t('cartoGabaritNew')}</span> : null}
                  </div>
                  {/* Ticket 6991e1d8 (Gael : « je veux choisir les propriétés du flux que je veux
                      afficher dans la fiche. je veux les cocher ») : sous une case cochée, les
                      propriétés de la relation, cochées d'office et réglées sens par sens. Une case
                      décochée les cache sans oublier ce qui y est décoché. */}
                  {caseChecked && c.proprietes.length > 0 ? (
                    <div
                      role="group"
                      className="stack carto-gabarit-relation-properties"
                      aria-label={t('cartoGabaritRelationProperties', { relation: group.title, direction })}
                    >
                      <span className="small muted">{t('cartoGabaritRelationPropertiesHint')}</span>
                      {c.proprietes.map((p) => (
                        <label key={p.nom} className="row carto-gabarit-item">
                          <input
                            type="checkbox"
                            checked={!uncheckedRelation.includes(p.nom)}
                            disabled={readOnly}
                            onChange={(e) => onChange(toggleRelationProperty(gabarit, c, p.nom, e.target.checked))}
                          />
                          <span>{p.libelle}</span>
                          {isNewRelationProperty(c, p.nom) ? <span className="badge carto-badge-new">{t('cartoGabaritNew')}</span> : null}
                        </label>
                      ))}
                    </div>
                  ) : null}
                </div>
              )
            })}
          </fieldset>
        ))}
      </div>
      <FichePreview spaceId={spaceId} branchId={branchId} slug={slug} name={gabarit.nom} setting={setting} />
    </div>
  )
}

function FichePreview({
  spaceId,
  branchId,
  slug,
  name,
  setting,
}: {
  spaceId: string
  branchId: string
  slug: string
  name: string
  setting: string | null
}) {
  const { t } = useTranslation()
  // Même requête (et même cache) que la liste de la cartographie ; seuls les objets dont
  // la fiche peut être consultée sont proposés (le serveur refuse les autres).
  const objects = useQuery({
    queryKey: ['carto-objects', spaceId, branchId],
    queryFn: () => api.listCartoObjects(spaceId, branchId),
  })
  const mine = useMemo(
    () =>
      (objects.data?.objects ?? [])
        .filter((o) => o.type === slug && o.viewable !== false)
        .sort((a, b) => (a.name || a.key).localeCompare(b.name || b.key) || a.key.localeCompare(b.key)),
    [objects.data, slug],
  )
  const [picked, setPicked] = useState<string | null>(null)
  const objet = mine.find((o) => o.key === picked)?.key ?? mine[0]?.key ?? null
  const preview = useQuery({
    queryKey: ['carto-fiche-preview', spaceId, branchId, slug, objet, name, setting],
    queryFn: () => {
      const reglage: Partial<CartoGabarit> = JSON.parse(setting ?? '{}') as CartoGabarit
      delete reglage.nom
      return api.previewCartoFiche(spaceId, branchId, slug, { objet: objet ?? '', nom: name, reglage })
    },
    enabled: objet !== null && setting !== null,
    placeholderData: (previous) => previous,
  })
  return (
    <div className="stack carto-gabarit-preview">
      <div className="row">
        <label htmlFor="carto-gabarit-object">{t('cartoGabaritPreviewObject')}</label>
        <select
          id="carto-gabarit-object"
          className="select"
          value={objet ?? ''}
          disabled={mine.length === 0}
          onChange={(e) => setPicked(e.target.value)}
        >
          {mine.map((o) => (
            <option key={o.key} value={o.key}>
              {o.name ? `${o.name} (${o.key})` : o.key}
            </option>
          ))}
        </select>
      </div>
      {objects.data && mine.length === 0 ? <p className="empty-note">{t('cartoGabaritPreviewNoObject')}</p> : null}
      <ErrorList messages={preview.error ? errorMessages(t, preview.error) : []} />
      {preview.data ? (
        <>
          <p className="muted small">
            {t('cartoGabaritPreviewSize', { count: preview.data.tokens })} · <span className="mono">{preview.data.chemin}</span>
          </p>
          <pre className="code-block carto-gabarit-fiche" aria-label={t('cartoGabaritPreviewLabel')}>
            {preview.data.fiche}
          </pre>
        </>
      ) : null}
    </div>
  )
}
