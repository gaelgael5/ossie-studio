import { type ReactNode, Suspense, createContext, useContext, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { api } from '../apiClient'
import type {
  ContratFormat,
  RawContractChoice,
  RawContractDetail,
  RawContractItem,
  RawContractObject,
  RawContractOperation,
  RawContractSchema,
} from '../apiClient'
import { errorMessages } from '../errors'
import { ErrorList } from '../components/ErrorList'
import { CodeViewer, codeLanguageOf } from '../components/CodeViewer'
import { MarkdownView } from '../components/MarkdownView'
import { baseName, downloadText } from '../components/downloadText'
import { ExposurePanel } from '../contrats/Exposure'
import { lazyChunk } from '../lazyChunk'
import { ContractPropertyFilter, findProperties, locateMatch, matchesQuery } from './ContractPropertyFilter'

// Swagger UI pèse plusieurs centaines de Ko : il n'est chargé qu'à l'ouverture de son onglet.
const SwaggerView = lazyChunk(() => import('../contrats/SwaggerView'))

const STALE_MS = 30_000

/** Objets du contrat, pour dire une référence en mots (liste ou objet, nom affiché). */
const SchemasContext = createContext<Record<string, RawContractObject>>({})

/** Nom en dur de la copie intégrale d'un contrat OpenAPI (ticket e79d008f). */
export const FULL_CONTRACT_NAME = 'contrat.full.openapi.yaml'

/** Noms en dur des copies intégrales, par format (GraphQL et WSDL : ticket 072448de ;
 * Avro, extension d'origine gardée : ticket a4aa2865), du plus long au plus court pour
 * qu'un suffixe ne masque pas l'autre. */
export const FULL_CONTRACT_NAMES: readonly { name: string; format: ContratFormat }[] = [
  { name: 'contrat.full.graphql.json', format: 'graphql' },
  { name: FULL_CONTRACT_NAME, format: 'openapi' },
  { name: 'contrat.full.graphql', format: 'graphql' },
  { name: 'contrat.full.wsdl', format: 'wsdl' },
  { name: 'contrat.full.avro.avsc', format: 'avro' },
  { name: 'contrat.full.avro.avpr', format: 'avro' },
]

/** Le nom en dur que porte une copie de contrat, ou null. */
export function fullContractName(path: string): string | null {
  return FULL_CONTRACT_NAMES.find((n) => path.endsWith(n.name))?.name ?? null
}

/** Suffixe du contrat OpenAPI reconstruit depuis le code (ticket a3be8bb0), à la racine de
 * raw : `<clé de la classe>.code.openapi.yaml` depuis le ticket 15b74980 (un par
 * contrôleur), `<clé du module>…` pour une source collectée avant. */
export const CODE_CONTRACT_SUFFIX = '.code.openapi.yaml'

/** D'où vient un contrat reconstruit, pour son en-tête. Ticket 15b74980 : « Reconstruit
 * depuis le contrôleur X du module Y » ; un contrat d'avant (par module) garde son texte. */
function codeContractOrigin(
  t: TFunction,
  c: Pick<RawContractItem, 'scope' | 'title' | 'module' | 'module_title'>,
): string {
  const module = c.module_title || c.module
  if (c.scope === 'class' || c.scope === 'file') {
    const key = c.scope === 'class' ? 'fromClass' : 'fromFile'
    return module
      ? t(`rawContract.${key}`, { name: c.title, module })
      : t(`rawContract.${key}NoModule`, { name: c.title })
  }
  return c.module ? t('rawContract.fromModule', { module: c.title || c.module }) : t('rawContract.fromNoModule')
}

/** Le fichier collecté d'un contrat (copie ou contrat reconstruit) et sa « clé de fichier » :
 * son nom sans le suffixe fixe que la collecte ajoute. Gael, 15/12/2026 (ticket d3b5a4d9) :
 * « dans la clef du contrat exposé il faudrait que l'on y pose la clef du fichier ». Une
 * copie nommée seulement du suffixe (collecte d'avant) a une clé vide : la fenêtre
 * d'exposition revient alors au titre du contrat. */
export function collectedFile(path: string): { name: string; key: string } {
  const name = path.split('/').pop() ?? path
  const suffix = [...FULL_CONTRACT_NAMES.map((n) => n.name), CODE_CONTRACT_SUFFIX.slice(1)].find(
    (s) => name === s || name.endsWith(`.${s}`),
  )
  return { name, key: suffix ? name.slice(0, Math.max(0, name.length - suffix.length - 1)) : name }
}

/** Un contrat reconstruit depuis le code (ticket 4896fcb6) : un nom de fichier sans dossier. */
export function isCodeContract(path: string): boolean {
  return path.endsWith(CODE_CONTRACT_SUFFIX) && !path.includes('/')
}

// Ticket 4896fcb6 : sans lui, le contrat reconstruit s'ouvrait comme un document markdown.
export function isContractSelection(sel: string): boolean {
  return fullContractName(sel) !== null || isCodeContract(sel)
}

/** Famille d'un contrat pour le filtre « Type » : son format, sauf un contrat reconstruit
 * depuis le code, de sa propre famille (comme `contract_family` côté serveur). Gael
 * (13/12/2026, ticket 4896fcb6) : « que les contrats construits à partir des classes
 * soient identifiables en sélectionnant un type : "Contrat OpenAPI auto-buildé" ». */
export const CODE_CONTRACT_FAMILY = 'openapi-code'
export function contractFamily(c: { format?: ContratFormat; origin?: string }): string {
  return c.origin === 'code' ? CODE_CONTRACT_FAMILY : (c.format ?? 'openapi')
}

/** Le pictogramme d'un format de contrat. */
export const CONTRACT_GLYPHS: Record<ContratFormat, string> = {
  openapi: 'OAS',
  graphql: 'GQL',
  wsdl: 'WSDL',
  avro: 'AVRO',
  fichiers: 'FIC',
  messages: 'MOM',
}

// Gael : « un affichage que même un enfant comprendrait ». Chaque méthode HTTP
// devient un verbe de tous les jours, avec sa couleur ; le mot technique reste
// lisible à côté pour qui le connaît.
const VERBS = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE'] as const
const verbKey = (method: string) =>
  (VERBS as readonly string[]).includes(method) ? method.toLowerCase() : 'other'

/** Famille d'un code de réponse : ce que l'écran en dit en un mot. */
function responseKey(code: string): string {
  if (code === 'default') return 'default'
  if (
    ['200', '201', '202', '204', '400', '401', '403', '404', '409', '422', '429', '500', '503'].includes(code)
  )
    return code
  return `${code.charAt(0)}xx`
}

function responseTone(code: string): string {
  if (code.startsWith('2')) return 'ok'
  if (code.startsWith('4')) return 'warn'
  if (code.startsWith('5')) return 'bad'
  return 'neutral'
}

export function RawContractPage({
  spaceId,
  branchId,
  slug,
  path,
  onBack,
  backLabel,
  onOpenObject,
}: {
  spaceId: string
  branchId: string
  slug: string
  path: string
  onBack: () => void
  /** Le texte du bouton de retour quand il ne ramène pas aux vignettes. */
  backLabel?: string
  /** Ouvre un objet découpé (fichier schéma de `raw/`). */
  onOpenObject: (file: string) => void
}) {
  const { t } = useTranslation()
  const [tab, setTab] = useState<'readable' | 'swagger' | 'yaml'>('readable')
  const contract = useQuery({
    queryKey: ['rawContract', spaceId, branchId, slug, path],
    queryFn: () => api.getRawContract(spaceId, branchId, slug, path),
    staleTime: STALE_MS,
    retry: false,
  })
  const data = contract.data
  const format: ContratFormat = data?.format ?? 'openapi'
  // Reconstruit depuis le code (ticket 4896fcb6) : nommé par son contrôleur et son module
  // (ticket 15b74980) ; pas de dépôt d'origine à télécharger sous son nom.
  const fromCode = data?.origin === 'code'
  // La vue Swagger s'ouvre même quand la lecture facile n'y arrive pas : Swagger UI dit
  // lui-même ce qui ne va pas dans le fichier.
  const showSwagger = tab === 'swagger'
  const showYaml = tab === 'yaml' || (data && !data.readable && !showSwagger)
  return (
    <div className="raw-exclusive">
      <div className="raw-exclusive-nav">
        <button type="button" className="btn btn-sm" onClick={onBack}>
          {backLabel ?? t('rawBackToTiles')}
        </button>
      </div>
      {contract.isLoading ? (
        <p aria-busy="true">
          <span className="spinner" aria-hidden="true" /> {t('rawLoading')}
        </p>
      ) : data ? (
        <section className="panel oas">
          <header className="oas-head">
            <span className={`raw-glyph raw-glyph-oas raw-glyph-${format}`}>{CONTRACT_GLYPHS[format]}</span>
            <div>
              <h2>{data.readable?.title || data.title || t('rawContract.untitled')}</h2>
              <div className="mono small muted">
                {path.split('/').pop()} ·{' '}
                {fromCode ? codeContractOrigin(t, data) : t('rawContract.from', { source: data.source })}
              </div>
            </div>
            {/* Télécharger le contrat tel que la collecte l'a copié, sous son nom dans le dépôt. */}
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => downloadText(fromCode ? path : baseName(data.source), data.yaml)}
            >
              {t('contratDownload')}
            </button>
          </header>
          {/* « Exposer… » et badges « Exposé · <clé> » (ticket 072448de), contrats
              reconstruits compris (ticket a3007ecb, Gael 15/12/2026 : « les rendre
              exposables »). Un contrat reconstruit se désigne par son fichier dans raw,
              stable d'une collecte à l'autre : son fichier d'origine (`source`) est celui
              de la classe, que plusieurs contrats pourraient partager. */}
          <ExposurePanel
            spaceId={spaceId}
            branchId={branchId}
            source={slug}
            path={fromCode ? path : data.source}
            target={{ kind: 'version', format, title: data.readable?.title || data.title, file: collectedFile(path) }}
          />
          {format !== 'openapi' ? (
            // GraphQL, WSDL et Avro : le texte brut (Gael : « ok »).
            <CodeViewer value={data.yaml} label={data.title || path} maxHeight={760} language={codeLanguageOf(path)} />
          ) : (
            <>
              <div className="tabs" role="tablist">
                <button
                  type="button"
                  role="tab"
                  aria-selected={!showYaml && !showSwagger}
                  className={`tab${!showYaml && !showSwagger ? ' active' : ''}`}
                  disabled={!data.readable}
                  onClick={() => setTab('readable')}
                >
                  {t('rawContract.tabReadable')}
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={showSwagger}
                  className={`tab${showSwagger ? ' active' : ''}`}
                  onClick={() => setTab('swagger')}
                >
                  {t('contratSwagger')}
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={!!showYaml}
                  className={`tab${showYaml ? ' active' : ''}`}
                  onClick={() => setTab('yaml')}
                >
                  {t('rawContract.tabYaml')}
                </button>
              </div>
              {showSwagger ? (
                <Suspense fallback={<p className="muted">{t('loading')}</p>}>
                  <SwaggerView key={path} spec={data.yaml} />
                </Suspense>
              ) : showYaml ? (
                <>
                  {!data.readable ? <p className="muted">{t('rawContract.unreadable')}</p> : null}
                  <CodeViewer value={data.yaml} label={data.title || path} maxHeight={760} />
                </>
              ) : (
                <ContractReadableView view={data.readable!} onOpenObject={onOpenObject} />
              )}
            </>
          )}
        </section>
      ) : (
        <ErrorList messages={errorMessages(t, contract.error)} />
      )}
    </div>
  )
}

/** La « lecture facile » d'un contrat OpenAPI (opérations, graphe, objets) ; reprise
 * par l'espace Contrats pour une version OpenAPI (ticket 872a2cd7). */
export function ContractReadableView({
  view,
  onOpenObject,
  schemaCount,
  operationExtra,
}: {
  view: NonNullable<RawContractDetail['readable']>
  onOpenObject: (file: string) => void
  /** Schémas complémentaires d'une opération (`METHODE /chemin`, ticket 91d29a37) : leur
   * nombre, montré dans la liste ; facultatif (l'explorateur raw n'en a pas). */
  schemaCount?: (operation: string) => number
  /** Ce que la fiche du contrat ajoute sous l'opération choisie (lien vers ses schémas). */
  operationExtra?: (operation: string) => ReactNode
}) {
  const { t } = useTranslation()
  // Ticket 82686dc0 (Gael) : « sur le clic d'une méthode … une vue graph comme
  // pour les vignettes ; au clic sur un objet, les propriétés sur la droite ».
  // La sélection reste dans l'écran (pas dans l'adresse) : c'est une lecture.
  const [opIndex, setOpIndex] = useState(0)
  const [objectName, setObjectName] = useState<string | null>(null)
  // Filtre des propriétés (Gael, 04/12/2026) : la saisie surligne aussi les propriétés
  // trouvées de l'objet ouvert à droite.
  const [filter, setFilter] = useState('')
  // Bloc « modèle » (ticket c62f94e9), à la place de la liste des objets : il
  // suit l'élément cliqué dans le graphe de l'action. Gael : un objet porte son
  // modèle (sur un contrat réel, c'est Transaction) ; un autre clic le met à jour ; un
  // élément sans modèle (réponse sans objet) efface le bloc.
  const [model, setModel] = useState<ModelRoot | null>(null)
  const op = view.operations[opIndex] as RawContractOperation | undefined
  const detail = objectName ? view.schemas[objectName] : undefined
  // Gael (ticket 2ae63415) : inutile de lister en bas les objets déjà
  // cliquables dans le graphe ; la liste suit l'action et la profondeur.
  const [depth, setDepth] = useState(1)
  const labels = useGraphLabels(view.schemas)
  const otherObjects = useMemo(() => {
    if (!op) return view.objects
    const ofAction = operationObjects(op, view.schemas, depth, labels)
    return view.objects.filter((o) => !ofAction.has(o.name))
  }, [op, view.objects, view.schemas, depth, labels])
  // Rangées par premier tag : c'est ainsi que l'auteur du contrat a groupé ses
  // opérations ; sans tag, une seule liste.
  const groups = new Map<string, { op: RawContractOperation; index: number }[]>()
  view.operations.forEach((o, index) => {
    const key = o.tags[0] ?? ''
    groups.set(key, [...(groups.get(key) ?? []), { op: o, index }])
  })
  const verbsUsed = VERBS.filter((v) => view.operations.some((o) => o.method === v))
  // Réponse cliquée dans le graphe (ticket 9690c95c) : le panneau la montre,
  // même quand elle ne renvoie aucun objet (500), et son nœud est mis en avant.
  const [responseCode, setResponseCode] = useState<string | null>(null)
  const pick = (name: string) => {
    setResponseCode(null)
    setObjectName(view.schemas[name] ? name : null)
  }
  // Un modèle sans structure à montrer (ticket 407d6b87) n'ouvre pas de bloc : l'objet
  // seul est montré à droite. Rend vrai quand le bloc s'ouvre.
  const modelOf = (title: string, key: string, roots: { name: string; card: string }[], empty = '') => {
    const open = roots.length === 0 || needsModel(roots, view.schemas)
    setModel(open ? { key, title, roots, empty } : null)
    return open
  }
  const graphObject = (name: string) => {
    pick(name)
    modelOf(t('rawContract.modelOf', { name: objectTitle(t, view.schemas[name], name) }), `obj:${name}`, [
      { name, card: '1' },
    ])
  }
  // La saisie du filtre « clique » le premier objet trouvé dans la chaîne : l'action qui
  // le montre, la profondeur qu'il faut, l'élément du graphe et son bloc « modèle ».
  // `only` : un résultat choisi dans la liste.
  const objectsAt = (index: number, d: number) => operationObjects(view.operations[index], view.schemas, d, labels)
  const showMatch = (query: string, only?: string) => {
    const matches = findProperties(view.schemas, query).filter((m) => !only || m.object === only)
    const found = locateMatch(matches, opIndex, view.operations.length, objectsAt)
    if (!found) return
    if (found.opIndex !== null) {
      setOpIndex(found.opIndex)
      // La profondeur choisie n'est jamais réduite ; elle monte s'il le faut pour montrer l'objet.
      if (found.depth > depth) setDepth(found.depth)
    }
    graphObject(found.object)
  }
  const graphOp = () => {
    if (!op) return
    const roots = carried(op.body)
    const open = modelOf(
      `${t('rawContract.bodyTitle')} ${op.method} ${op.path}`,
      'body',
      roots,
      op.body ? t('rawContract.bodyNoObject') : t('rawContract.bodyNone'),
    )
    if (!open) pick(roots[0].name)
  }
  const graphResponse = (code: string) => {
    setResponseCode(code)
    setObjectName(null)
    const roots = carried(op?.responses.find((r) => r.code === code))
    if (roots.length === 0) setModel(null)
    else {
      const open = modelOf(
        t('rawContract.modelOf', { name: `${responseWords(t, code)} (${code})` }),
        `resp:${code}`,
        roots,
      )
      // Objet simple : ses propriétés suivent la réponse, à droite.
      if (!open && view.schemas[roots[0].name]) setObjectName(roots[0].name)
    }
  }
  return (
    <SchemasContext.Provider value={view.schemas}>
      <div className="oas-body">
        <div className="oas-intro">
          <p className="oas-lead">
            {view.operations.length > 0
              ? t('rawContract.lead', { count: view.operations.length })
              : t('rawContract.noOperation')}
          </p>
          {view.description ? <OasDescription text={view.description} label={t('rawContract.description')} /> : null}
          <dl className="oas-facts">
            {view.version ? (
              <>
                <dt>{t('rawContract.version')}</dt>
                <dd>{view.version}</dd>
              </>
            ) : null}
            {view.servers.length > 0 ? (
              <>
                <dt>{t('rawContract.servers', { count: view.servers.length })}</dt>
                <dd className="mono">{view.servers.join(' · ')}</dd>
              </>
            ) : null}
            <dt>{t('rawContract.objectsCount')}</dt>
            <dd>{view.objects.length}</dd>
          </dl>
          {verbsUsed.length > 0 ? (
            <div className="oas-legend" aria-label={t('rawContract.legend')}>
              {verbsUsed.map((v) => (
                <span key={v} className={`oas-verb oas-verb-${verbKey(v)}`}>
                  {t(`rawContract.verb.${verbKey(v)}`)} <span className="oas-verb-http">{v}</span>
                </span>
              ))}
              <span className="small muted">{t('rawContract.legendHint')}</span>
            </div>
          ) : null}
        </div>

        <ContractPropertyFilter
          schemas={view.schemas}
          query={filter}
          onQuery={(q) => {
            setFilter(q)
            showMatch(q)
          }}
          onPick={(name) => showMatch(filter, name)}
          titleOf={(name) => objectTitle(t, view.schemas[name], name)}
        />

        <div className="oas-explore">
          {view.operations.length > 0 ? (
            <nav className="oas-op-list" aria-label={t('rawContract.operationsLabel')}>
              {[...groups.entries()].map(([tag, ops]) => (
                <div key={tag || '-'} className="oas-group">
                  {groups.size > 1 || tag ? (
                    <h3 className="panel-label">{tag || t('rawContract.otherGroup')}</h3>
                  ) : null}
                  {ops.map(({ op: o, index }) => (
                    <button
                      key={`${o.method} ${o.path}`}
                      type="button"
                      className={`oas-op-item oas-op-${verbKey(o.method)}${index === opIndex ? ' selected' : ''}`}
                      aria-pressed={index === opIndex}
                      onClick={() => {
                        setOpIndex(index)
                        setObjectName(null)
                        setResponseCode(null)
                        setModel(null)
                      }}
                    >
                      <span className={`oas-verb oas-verb-${verbKey(o.method)}`}>
                        {t(`rawContract.verb.${verbKey(o.method)}`)}{' '}
                        <span className="oas-verb-http">{o.method}</span>
                      </span>
                      <span className="mono oas-path">{o.path}</span>
                      {o.summary ? <span className="oas-summary small">{o.summary}</span> : null}
                      {o.deprecated ? <span className="pill">{t('rawContract.deprecated')}</span> : null}
                      <RouteAttributePill op={o} />
                      {schemaCount && schemaCount(`${o.method} ${o.path}`) > 0 ? (
                        <span className="pill">{t('contratSchemaCount', { count: schemaCount(`${o.method} ${o.path}`) })}</span>
                      ) : null}
                    </button>
                  ))}
                </div>
              ))}
            </nav>
          ) : null}

          <div className="oas-main">
            {op ? (
              <>
                {/* Le graphe d'abord : c'est la vue de l'action (Gael) ; le détail en mots suit. */}
                <ContractGraph
                  op={op}
                  schemas={view.schemas}
                  selected={objectName}
                  onPick={graphObject}
                  onOpClick={graphOp}
                  onResponseClick={graphResponse}
                  selectedResponse={responseCode}
                  depth={depth}
                  setDepth={setDepth}
                />
                {/* Le modèle juste sous le graphe (ticket 407d6b87, Gael : « juste en
                    dessous du premier diagramme ») ; le détail en mots suit. */}
                {model ? (
                  <ModelGraph
                    key={`${opIndex}:${model.key}`}
                    model={model}
                    schemas={view.schemas}
                    selected={objectName}
                    onPick={pick}
                    onClose={() => setModel(null)}
                  />
                ) : null}
                <Operation op={op} onPick={pick} />
                {operationExtra ? operationExtra(`${op.method} ${op.path}`) : null}
              </>
            ) : null}
            {otherObjects.length > 0 ? (
              <section className="oas-group">
                <h3 className="panel-label">{t('rawContract.objectsTitle')}</h3>
                <p className="small muted">{t('rawContract.objectsHint')}</p>
                <div className="oas-objects">
                  {otherObjects.map((o) => (
                    <button
                      key={o.name}
                      type="button"
                      className={`btn btn-sm${o.name === objectName ? ' btn-primary' : ''}`}
                      onClick={() => pick(o.name)}
                    >
                      {o.name}
                    </button>
                  ))}
                </div>
              </section>
            ) : null}
          </div>

          <aside className="panel oas-props" aria-label={t('rawContract.propsLabel')}>
            {op && responseCode ? (
              <>
                <ResponsePanel op={op} code={responseCode} onPick={pick} />
                {/* Réponse qui renvoie un objet simple (ticket 407d6b87) : ses propriétés suivent. */}
                {detail ? (
                  <ObjectPanel detail={detail} onPick={pick} onOpenObject={onOpenObject} highlight={filter} />
                ) : null}
              </>
            ) : detail ? (
              <ObjectPanel detail={detail} onPick={pick} onOpenObject={onOpenObject} highlight={filter} />
            ) : (
              <p className="muted">{t('rawContract.propsHint')}</p>
            )}
          </aside>
        </div>
      </div>
    </SchemasContext.Provider>
  )
}

/** L'attribut de route maison qui a placé l'opération (ticket 59235e4e). Gael veut voir
 * quelles opérations sont exposées à l'extérieur ; l'écran montre le nom tel qu'écrit
 * dans le code et la description de sa classe en infobulle, sans les interpréter. */
function RouteAttributePill({ op }: { op: RawContractOperation }) {
  const { t } = useTranslation()
  const mark = op.route_attribute
  if (!mark) return null
  const hint = [
    mark.description || t('rawContract.routeAttribute', { name: mark.name }),
    mark.inferred ? t('rawContract.routeAttributeInferred') : '',
  ]
    .filter(Boolean)
    .join(' ')
  return (
    <span className="pill mono" title={hint}>
      {mark.name}
    </span>
  )
}

function Operation({ op, onPick }: { op: RawContractOperation; onPick: (name: string) => void }) {
  const { t } = useTranslation()
  const verb = verbKey(op.method)
  return (
    <div className={`oas-op oas-op-${verb}`}>
      <div className="oas-op-head">
        <span className={`oas-verb oas-verb-${verb}`}>
          {t(`rawContract.verb.${verb}`)} <span className="oas-verb-http">{op.method}</span>
        </span>
        <span className="mono oas-path">{op.path}</span>
        <span className="oas-summary">{op.summary || op.operation_id}</span>
        <RouteAttributePill op={op} />
      </div>
      <div className="oas-op-body">
        <p className="oas-sentence">{t(`rawContract.sentence.${verb}`, { path: op.path })}</p>
        {op.description ? <OasDescription text={op.description} label={op.summary || op.path} /> : null}
        <div className="oas-columns">
          <div className="oas-col oas-give">
            <h4>{t('rawContract.give')}</h4>
            {op.parameters.length === 0 && !op.body ? (
              <p className="muted">{t('rawContract.giveNothing')}</p>
            ) : (
              <ul>
                {op.parameters.map((p) => (
                  <li key={`${p.in}:${p.name}`}>
                    <strong className="mono">{p.name}</strong>{' '}
                    <span className={`pill ${p.required ? 'oas-required' : ''}`}>
                      {p.required ? t('rawContract.required') : t('rawContract.optional')}
                    </span>{' '}
                    <span className="muted">{t(`rawContract.in.${p.in}`, { defaultValue: p.in })}</span>
                    {p.schema ? (
                      <>
                        {' — '}
                        <SchemaWords schema={p.schema} onPick={onPick} />
                      </>
                    ) : null}
                    {p.description ? <div className="small muted">{p.description}</div> : null}
                  </li>
                ))}
                {op.body ? (
                  <li>
                    <strong>{t('rawContract.body')}</strong>{' '}
                    <span className={`pill ${op.body.required ? 'oas-required' : ''}`}>
                      {op.body.required ? t('rawContract.required') : t('rawContract.optional')}
                    </span>
                    {op.body.schema ? (
                      <>
                        {' — '}
                        <SchemaWords schema={op.body.schema} onPick={onPick} />
                      </>
                    ) : null}
                    {op.body.description ? <div className="small muted">{op.body.description}</div> : null}
                  </li>
                ) : null}
              </ul>
            )}
          </div>
          <div className="oas-col oas-get">
            <h4>{t('rawContract.get')}</h4>
            {op.responses.length === 0 ? (
              <p className="muted">{t('rawContract.getNothing')}</p>
            ) : (
              <ul>
                {op.responses.map((r) => (
                  <li key={r.code}>
                    <span className={`oas-code oas-code-${responseTone(r.code)}`}>
                      {responseWords(t, r.code)}
                      <span className="oas-verb-http">{r.code}</span>
                    </span>
                    {r.schema ? (
                      <>
                        {' '}
                        {t('rawContract.youGet')} <SchemaWords schema={r.schema} onPick={onPick} />
                      </>
                    ) : null}
                    {r.description ? <div className="small muted">{r.description}</div> : null}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
        {op.operation_id ? (
          <div className="small muted">
            {t('rawContract.technicalName')} <span className="mono">{op.operation_id}</span>
          </div>
        ) : null}
      </div>
    </div>
  )
}

function responseWords(t: (key: string, opts?: Record<string, unknown>) => string, code: string): string {
  return t(`rawContract.code.${responseKey(code)}`, { defaultValue: t('rawContract.code.other') })
}

/** Objets cités par un schéma, avec leur cardinalité (« n » dans une liste). */
function refsOf(schema: RawContractSchema | null | undefined, card = '1'): { name: string; card: string }[] {
  if (!schema) return []
  switch (schema.kind) {
    case 'ref':
      return [{ name: schema.name, card }]
    case 'list':
      return refsOf(schema.of, 'n')
    case 'oneOf':
    case 'anyOf':
    case 'allOf':
      return schema.options.flatMap((o) => refsOf(o, card))
    default:
      return []
  }
}

// Même dessin que le graphe des vignettes (RawGraph) : colonnes de nœuds SVG,
// liens courbes libellés. À gauche ce qu'on donne, au centre la méthode, à
// droite les réponses puis ce qu'elles renvoient ; chaque objet n'apparaît
// qu'une fois (première place gagnée), ce qui coupe les références circulaires.
const G_NODE_W = 165
const G_NODE_H = 44
const G_COL_GAP = 70
const G_ROW_GAP = 18
const G_PAD = 20
// Au-delà de ce nombre de liens, libellés abrégés (complets au survol ou au clic).
const SHORT_LABELS_FROM = 8
const SHORT_LABEL_CHARS = 9
// Caractères qui tiennent dans l'écart entre deux colonnes (police mono 10 px).
const FIT_LABEL_CHARS = 11

type GNode = {
  id: string
  level: number
  kind: 'op' | 'response' | 'object'
  title: string
  sub: string
  tone: string
  /** Graphe du corps : ▸ dépliable, ▾ déplié, vide sans objet cité. */
  mark?: string
}
type GEdge = { from: string; to: string; label: string }

export interface GraphLabels {
  body: string
  response: (code: string) => string
  fields: (n: number) => string
  /** Nom affiché d'un objet : les objets en ligne (« ~body:0 ») ont un libellé. */
  title: (name: string) => string
  /** Sous-titre d'un nœud liste. */
  list?: string
  /** Sous-titre d'une énumération : « liste de choix · N » (ticket 407d6b87). */
  choices?: (n: number) => string
}

/** Les choix d'une énumération (ticket 407d6b87) : tous ceux que donne le serveur,
 * sinon ceux de sa forme (douze au plus). Vide : ce n'est pas une énumération. */
export function enumChoices(detail: RawContractObject | undefined): RawContractChoice[] {
  if (!detail) return []
  if (detail.choices && detail.choices.length > 0) return detail.choices
  const shape = detail.shape
  if (detail.properties.length === 0 && shape.kind === 'type' && shape.enum && shape.enum.length > 0)
    return shape.enum.map((name) => ({ name }))
  return []
}

/** Un bloc « modèle » n'a d'intérêt que s'il montre une structure (ticket 407d6b87,
 * Gael : « quand le type sélectionné n'a que des propriétés simples … affiche simplement
 * les propriétés sur la droite ») : plusieurs racines, ou une racine qui cite un objet
 * ayant lui-même des propriétés. Une énumération citée n'en a pas. */
export function needsModel(
  roots: { name: string; card: string }[],
  schemas: Record<string, RawContractObject>,
): boolean {
  if (roots.length !== 1) return roots.length > 1
  const root = roots[0].name
  return (schemas[root]?.properties ?? []).some((prop) =>
    refsOf(prop.schema).some((r) => r.name !== root && (schemas[r.name]?.properties.length ?? 0) > 0),
  )
}

/** Objets que cite le corps, de proche en proche. Le graphe de l'action ne les déplie
 * plus (ticket 407d6b87 : seul l'objet envoyé est à gauche, son modèle s'ouvre au clic),
 * mais ce sont des objets de l'action : la liste du bas et le filtre en tiennent compte. */
function bodyObjects(op: RawContractOperation, schemas: Record<string, RawContractObject>): Set<string> {
  const seen = new Set<string>()
  const queue = carried(op.body).map((r) => r.name)
  for (let i = 0; i < queue.length; i += 1) {
    const name = queue[i]
    if (seen.has(name)) continue
    seen.add(name)
    for (const prop of schemas[name]?.properties ?? []) for (const r of refsOf(prop.schema)) queue.push(r.name)
  }
  return seen
}

/** Les objets d'une action à une profondeur : ceux de son graphe et ceux de son corps. */
export function operationObjects(
  op: RawContractOperation,
  schemas: Record<string, RawContractObject>,
  depth: number,
  labels: GraphLabels,
): Set<string> {
  const names = bodyObjects(op, schemas)
  for (const n of buildOperationGraph(op, schemas, depth, labels).nodes)
    if (n.kind === 'object') names.add(n.id.slice(4))
  return names
}

/** Objets que transporte un corps ou une réponse : l'objet en ligne s'il y en a un. */
function carried(
  content:
    { schema?: RawContractSchema | null; inline?: { key: string; card: string } | null } | null | undefined,
): { name: string; card: string }[] {
  if (!content) return []
  if (content.inline) return [{ name: content.inline.key, card: content.inline.card }]
  return refsOf(content.schema)
}

/** Déplie, niveau par niveau, les objets cités par les propriétés (une seule
 * fois chacun). `dir` : +1 vers la droite, -1 vers la gauche. */
function expand(
  frontier: { name: string; level: number; dir: number }[],
  schemas: Record<string, RawContractObject>,
  depth: number,
  addObject: (name: string, level: number) => boolean,
  edges: GEdge[],
) {
  for (let step = 0; step < depth && frontier.length > 0; step += 1) {
    const next: typeof frontier = []
    for (const f of frontier) {
      for (const prop of schemas[f.name]?.properties ?? []) {
        for (const r of refsOf(prop.schema)) {
          const level = f.level + f.dir
          const added = addObject(r.name, level)
          const a = `obj:${f.name}`
          const b = `obj:${r.name}`
          const label = `${prop.name} · ${r.card}`
          if (a !== b) edges.push(f.dir > 0 ? { from: a, to: b, label } : { from: b, to: a, label })
          if (added) next.push({ name: r.name, level, dir: f.dir })
        }
      }
    }
    frontier = next
  }
}

function objectAdder(
  nodes: Map<string, GNode>,
  schemas: Record<string, RawContractObject>,
  labels: GraphLabels,
) {
  return (name: string, level: number) => {
    const id = `obj:${name}`
    if (nodes.has(id)) return false
    const props = schemas[name]?.properties.length ?? 0
    const choices = enumChoices(schemas[name]).length
    // Une liste décrite sur place (ticket 21566af3) se signale comme telle : elle ne
    // porte pas de champs, elle contient « item ». Une énumération aussi (ticket
    // 407d6b87) : ce n'est pas un objet, c'est une liste de choix.
    const tone = schemas[name]?.inline === 'list' ? 'list' : choices > 0 ? 'enum' : ''
    const sub =
      tone === 'list' && labels.list
        ? labels.list
        : tone === 'enum' && labels.choices
          ? labels.choices(choices)
          : labels.fields(props)
    nodes.set(id, { id, level, kind: 'object', title: labels.title(name), sub, tone })
    return true
  }
}

export function buildOperationGraph(
  op: RawContractOperation,
  schemas: Record<string, RawContractObject>,
  depth: number,
  labels: GraphLabels,
): { nodes: GNode[]; edges: GEdge[] } {
  const nodes = new Map<string, GNode>()
  const edges: GEdge[] = []
  const addObject = objectAdder(nodes, schemas, labels)
  nodes.set('op', {
    id: 'op',
    level: 0,
    kind: 'op',
    title: op.path,
    sub: op.method,
    tone: verbKey(op.method),
  })
  const frontier: { name: string; level: number; dir: number }[] = []
  // À gauche, le seul objet envoyé (ticket 407d6b87, Gael : « on veut juste afficher
  // l'objet qui est envoyé dans la méthode ») : ce qu'il cite se voit dans son modèle,
  // au clic. La profondeur ne déplie plus que les réponses.
  for (const r of carried(op.body)) {
    addObject(r.name, -1)
    edges.push({ from: `obj:${r.name}`, to: 'op', label: `${labels.body} · ${r.card}` })
  }
  for (const resp of op.responses) {
    const id = `resp:${resp.code}`
    nodes.set(id, {
      id,
      level: 1,
      kind: 'response',
      title: labels.response(resp.code),
      sub: resp.code,
      tone: responseTone(resp.code),
    })
    edges.push({ from: 'op', to: id, label: '' })
    for (const r of carried(resp)) {
      addObject(r.name, 2)
      edges.push({ from: id, to: `obj:${r.name}`, label: r.card })
      frontier.push({ name: r.name, level: 2, dir: 1 })
    }
  }
  expand(frontier, schemas, depth, addObject, edges)
  return { nodes: [...nodes.values()], edges }
}

/** Graphe du corps d'une action (ticket c62f94e9) : le paquet envoyé à gauche,
 * puis, pour chaque objet DÉPLIÉ, les objets que citent ses propriétés. Gael :
 * pas de profondeur ; un clic déplie les items de droite, un second les cache.
 * Un objet replié masque ce qui n'était visible que par lui ; chaque objet
 * n'apparaît qu'une fois (références circulaires coupées). */
export function buildBodyGraph(
  op: RawContractOperation,
  schemas: Record<string, RawContractObject>,
  expanded: ReadonlySet<string>,
  labels: GraphLabels,
): { nodes: GNode[]; edges: GEdge[] } {
  return buildModelGraph(carried(op.body), schemas, expanded, labels)
}

/** Modèle à partir de ses racines (un objet cliqué, le corps, une réponse). */
export function buildModelGraph(
  roots: { name: string; card: string }[],
  schemas: Record<string, RawContractObject>,
  expanded: ReadonlySet<string>,
  labels: GraphLabels,
): { nodes: GNode[]; edges: GEdge[] } {
  const nodes = new Map<string, GNode>()
  const edges: GEdge[] = []
  const addObject = objectAdder(nodes, schemas, labels)
  const childrenOf = (name: string) =>
    (schemas[name]?.properties ?? []).flatMap((prop) =>
      refsOf(prop.schema).map((r) => ({ ...r, field: prop.name })),
    )
  const queue = roots.map((r) => ({ name: r.name, level: 0 }))
  for (const r of queue) addObject(r.name, 0)
  for (let i = 0; i < queue.length; i += 1) {
    const { name, level } = queue[i]
    const children = childrenOf(name)
    const node = nodes.get(`obj:${name}`)
    if (node && children.length > 0) node.mark = expanded.has(name) ? '▾' : '▸'
    if (!expanded.has(name)) continue
    for (const c of children) {
      if (c.name === name) continue
      if (addObject(c.name, level + 1)) queue.push({ name: c.name, level: level + 1 })
      edges.push({ from: `obj:${name}`, to: `obj:${c.name}`, label: `${c.field} · ${c.card}` })
    }
  }
  return { nodes: [...nodes.values()], edges }
}

/** Dessin commun aux deux graphes : colonnes, liens libellés (abrégés quand ils
 * sont nombreux, complets au survol ou au clic), objets cliquables. */
function GraphCanvas({
  nodes,
  edges: rawEdges,
  label,
  selected,
  onPick,
  onOpClick,
  onResponseClick,
  selectedResponse,
}: {
  nodes: GNode[]
  edges: GEdge[]
  label: string
  selected: string | null
  onPick: (name: string) => void
  /** Clic sur le nœud de la méthode : montre le graphe de son corps. */
  onOpClick?: () => void
  /** Clic sur une réponse : le modèle de l'objet qu'elle renvoie. */
  onResponseClick?: (code: string) => void
  /** Code de la réponse cliquée, mise en avant comme un objet choisi. */
  selectedResponse?: string | null
}) {
  const { t } = useTranslation()
  // Gael : « quand il y a beaucoup de liens, afficher juste le début et le
  // reste au clic ou au survol ». Survol : temporaire ; clic : épinglé.
  const [hovered, setHovered] = useState<string | null>(null)
  const [pinned, setPinned] = useState<Set<string>>(new Set())
  const layout = useMemo(() => {
    // Plusieurs liens entre les deux mêmes objets (sendingDepot, recipientDepot) :
    // un seul trait, libellés réunis — comme le graphe des vignettes.
    const merged = new Map<string, GEdge>()
    for (const e of rawEdges) {
      const key = `${e.from}→${e.to}`
      const prev = merged.get(key)
      merged.set(key, prev ? { ...prev, label: [prev.label, e.label].filter(Boolean).join(', ') } : e)
    }
    const edges = [...merged.values()]
    const levels = [...new Set(nodes.map((n) => n.level))].sort((a, b) => a - b)
    const columns = new Map<number, GNode[]>()
    for (const n of nodes) columns.set(n.level, [...(columns.get(n.level) ?? []), n])
    const tallest = Math.max(1, ...[...columns.values()].map((c) => c.length))
    const height = G_PAD * 2 + tallest * (G_NODE_H + G_ROW_GAP) - G_ROW_GAP
    const pos = new Map<string, { x: number; y: number }>()
    levels.forEach((level, col) => {
      const column = columns.get(level) ?? []
      const columnHeight = column.length * (G_NODE_H + G_ROW_GAP) - G_ROW_GAP
      const top = (height - columnHeight) / 2
      column.forEach((n, i) =>
        pos.set(n.id, { x: G_PAD + col * (G_NODE_W + G_COL_GAP), y: top + i * (G_NODE_H + G_ROW_GAP) }),
      )
    })
    const width = Math.max(
      G_NODE_W + G_PAD * 2,
      G_PAD * 2 + levels.length * (G_NODE_W + G_COL_GAP) - G_COL_GAP,
    )
    // Libellé d'un lien posé du côté où il est seul : quand vingt liens
    // convergent vers un objet, leurs libellés au milieu se superposaient.
    const outCount = new Map<string, number>()
    const inCount = new Map<string, number>()
    for (const e of edges) {
      outCount.set(e.from, (outCount.get(e.from) ?? 0) + 1)
      inCount.set(e.to, (inCount.get(e.to) ?? 0) + 1)
    }
    const labelAtSource = (e: GEdge) => (outCount.get(e.from) ?? 0) <= (inCount.get(e.to) ?? 0)
    // Au-delà de quelques liens, les libellés sont abrégés (début seulement).
    const short = edges.length > SHORT_LABELS_FROM
    return { edges, pos, width, height, labelAtSource, short }
  }, [nodes, rawEdges])
  const cut = (text: string, max: number) => (text.length > max ? `${text.slice(0, max - 1)}…` : text)
  // Abrégé quand les liens sont nombreux, et toujours quand le libellé ne tient
  // pas dans l'écart entre deux colonnes (il passerait sous le nœud suivant) ;
  // complet au survol ou au clic.
  const labelOf = (key: string, text: string) =>
    key === hovered || pinned.has(key) ? text : cut(text, layout.short ? SHORT_LABEL_CHARS : FIT_LABEL_CHARS)
  const togglePin = (key: string) =>
    setPinned((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  return (
    <div className="raw-graph-canvas">
      <svg
        width={layout.width}
        height={layout.height}
        viewBox={`0 0 ${layout.width} ${layout.height}`}
        role="img"
        aria-label={label}
      >
        <defs>
          <marker
            id="oas-arrow"
            viewBox="0 0 10 10"
            refX="9"
            refY="5"
            markerWidth="7"
            markerHeight="7"
            orient="auto-start-reverse"
          >
            <path d="M0,0 L10,5 L0,10 z" className="raw-graph-arrow" />
          </marker>
        </defs>
        {layout.edges.map((e) => {
          const key = `${e.from}→${e.to}`
          const hot = key === hovered || pinned.has(key)
          const a = layout.pos.get(e.from)
          const b = layout.pos.get(e.to)
          if (!a || !b) return null
          const forward = b.x >= a.x
          const x1 = forward ? a.x + G_NODE_W : a.x
          const x2 = forward ? b.x : b.x + G_NODE_W
          const y1 = a.y + G_NODE_H / 2
          const y2 = b.y + G_NODE_H / 2
          const bend = Math.max(30, Math.abs(x2 - x1) / 2) * (forward ? 1 : -1)
          const d = `M${x1},${y1} C${x1 + bend},${y1} ${x2 - bend},${y2} ${x2},${y2}`
          return (
            <g
              key={key}
              className={`raw-graph-edge oas-edge${hot ? ' hot' : ''}`}
              onMouseEnter={() => setHovered(key)}
              onMouseLeave={() => setHovered(null)}
              onClick={() => e.label && togglePin(key)}
            >
              {/* Trait invisible et large : un lien fin se survole difficilement. */}
              <path d={d} className="oas-edge-hit" />
              <path d={d} markerEnd="url(#oas-arrow)" />
              {e.label ? (
                layout.labelAtSource(e) ? (
                  <text x={x1 + 6} y={y1 - 5} textAnchor="start">
                    {labelOf(key, e.label)}
                  </text>
                ) : (
                  <text x={x2 - 8} y={y2 - 5} textAnchor="end">
                    {labelOf(key, e.label)}
                  </text>
                )
              ) : null}
              <title>{e.label}</title>
            </g>
          )
        })}
        {nodes.map((n) => {
          const p = layout.pos.get(n.id)
          if (!p) return null
          const isObject = n.kind === 'object'
          const name = n.id.slice(4) // « obj:<nom> »
          const clickable =
            isObject || (n.kind === 'op' && !!onOpClick) || (n.kind === 'response' && !!onResponseClick)
          return (
            <g
              key={n.id}
              className={`raw-graph-node oas-node oas-node-${n.kind} oas-tone-${n.tone}${
                (isObject && name === selected) || (n.kind === 'response' && n.sub === selectedResponse)
                  ? ' center'
                  : ''
              }${clickable ? ' oas-node-clickable' : ''}`}
              transform={`translate(${p.x},${p.y})`}
              onClick={
                isObject
                  ? () => onPick(name)
                  : n.kind === 'op'
                    ? onOpClick
                    : n.kind === 'response' && onResponseClick
                      ? () => onResponseClick(n.sub)
                      : undefined
              }
              role={clickable ? 'button' : undefined}
              aria-label={clickable ? (n.kind === 'op' ? t('rawContract.showBody') : n.title) : undefined}
            >
              <title>
                {n.kind === 'op' ? `${n.sub} ${n.title} — ${t('rawContract.showBody')}` : n.title}
              </title>
              <rect width={G_NODE_W} height={G_NODE_H} rx={n.kind === 'object' ? 4 : 18} />
              <text x="10" y="19" className="raw-graph-node-title">
                {cut(n.title, 23)}
              </text>
              <text x="10" y="35" className="raw-graph-node-sub">
                {n.kind === 'op' ? t(`rawContract.verb.${n.tone}`) + ' · ' + n.sub : n.sub}
              </text>
              {n.mark ? (
                <text x={G_NODE_W - 18} y="28" className="oas-node-mark">
                  {n.mark}
                </text>
              ) : null}
            </g>
          )
        })}
      </svg>
    </div>
  )
}

function useGraphLabels(schemas: Record<string, RawContractObject>): GraphLabels {
  const { t } = useTranslation()
  return useMemo(
    () => ({
      body: t('rawContract.graphBody'),
      response: (code: string) => responseWords(t, code),
      fields: (n: number) => t('rawFields', { count: n }),
      title: (name: string) => objectTitle(t, schemas[name], name),
      list: t('rawContract.listNode'),
      choices: (n: number) => t('rawContract.enumNode', { count: n }),
    }),
    [t, schemas],
  )
}

/** Nom affiché d'un objet : son nom, ou « Le paquet envoyé » / « Réponse 200 »
 * pour un corps ou une réponse décrits en ligne. */
function objectTitle(
  t: (key: string, opts?: Record<string, unknown>) => string,
  detail: RawContractObject | undefined,
  name: string,
): string {
  // Liste ou objet décrits sur place : le nom de leur propriété, ou « item ».
  if (detail?.title) return detail.title
  if (detail?.inline === 'body') return t('rawContract.body')
  if (detail?.inline === 'response') return t('rawContract.responseObject', { code: detail.code ?? '' })
  return name
}

function DepthSelect({ value, onChange }: { value: number; onChange: (d: number) => void }) {
  const { t } = useTranslation()
  return (
    <label>
      {t('rawContract.graphDepth')}{' '}
      <select className="select" value={value} onChange={(e) => onChange(Number(e.target.value))}>
        {[0, 1, 2, 3].map((d) => (
          <option key={d} value={d}>
            {d}
          </option>
        ))}
      </select>
    </label>
  )
}

function ContractGraph({
  op,
  schemas,
  selected,
  onPick,
  onOpClick,
  onResponseClick,
  depth,
  setDepth,
  selectedResponse,
}: {
  op: RawContractOperation
  schemas: Record<string, RawContractObject>
  selected: string | null
  onPick: (name: string) => void
  onOpClick: () => void
  onResponseClick: (code: string) => void
  /** Profondeur tenue par l'écran : la liste des autres objets en dépend. */
  depth: number
  setDepth: (d: number) => void
  selectedResponse: string | null
}) {
  const { t } = useTranslation()
  const labels = useGraphLabels(schemas)
  const graph = useMemo(() => buildOperationGraph(op, schemas, depth, labels), [op, schemas, depth, labels])
  return (
    <section className="oas-graph raw-graph">
      <div className="raw-graph-controls">
        <h3 className="panel-label">{t('rawContract.graphTitle')}</h3>
        <DepthSelect value={depth} onChange={setDepth} />
        <span className="small muted">{t('rawContract.graphHint')}</span>
      </div>
      {op.responses.length === 0 && !op.body ? (
        <p className="empty-note">{t('rawContract.graphEmpty')}</p>
      ) : null}
      <GraphCanvas
        nodes={graph.nodes}
        edges={graph.edges}
        label={t('rawContract.graphLabel', { path: op.path })}
        selected={selected}
        onPick={onPick}
        onOpClick={onOpClick}
        onResponseClick={onResponseClick}
        selectedResponse={selectedResponse}
      />
    </section>
  )
}

type ModelRoot = { key: string; title: string; roots: { name: string; card: string }[]; empty: string }

/** Bloc « modèle » (ticket c62f94e9), à la place de la liste des objets : le
 * graphe de l'élément cliqué dans le graphe de l'action. Pas de profondeur
 * (Gael) : un clic sur un nœud affiche ses propriétés et déplie (▸) ou replie
 * (▾) les objets qu'il cite. Remonté à chaque nouveau modèle (clé) : il
 * repart avec sa seule racine dépliée. */
function ModelGraph({
  model,
  schemas,
  selected,
  onPick,
  onClose,
}: {
  model: ModelRoot
  schemas: Record<string, RawContractObject>
  selected: string | null
  onPick: (name: string) => void
  onClose: () => void
}) {
  const { t } = useTranslation()
  const labels = useGraphLabels(schemas)
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set(model.roots.map((r) => r.name)))
  const graph = useMemo(
    () => buildModelGraph(model.roots, schemas, expanded, labels),
    [model.roots, schemas, expanded, labels],
  )
  const clickObject = (name: string) => {
    onPick(name)
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(name)) next.delete(name)
      else next.add(name)
      return next
    })
  }
  return (
    <section className="oas-graph raw-graph oas-body-graph">
      <div className="raw-graph-controls">
        <h3 className="panel-label">{model.title}</h3>
        <button type="button" className="btn btn-sm" onClick={onClose}>
          {t('rawContract.bodyClose')}
        </button>
      </div>
      {graph.nodes.length === 0 ? (
        <p className="empty-note">{model.empty}</p>
      ) : (
        <>
          <p className="small muted">{t('rawContract.bodyHint')}</p>
          <GraphCanvas
            nodes={graph.nodes}
            edges={graph.edges}
            label={model.title}
            selected={selected}
            onPick={clickObject}
          />
        </>
      )}
    </section>
  )
}

/** Panneau de droite pour une réponse (ticket 9690c95c) : ce que dit le code,
 * la description du contrat et ce qu'elle renvoie, ou qu'elle ne renvoie rien. */
function ResponsePanel({
  op,
  code,
  onPick,
}: {
  op: RawContractOperation
  code: string
  onPick: (name: string) => void
}) {
  const { t } = useTranslation()
  const schemas = useContext(SchemasContext)
  const resp = op.responses.find((r) => r.code === code)
  if (!resp) return null
  const carriedObjects = carried(resp)
  return (
    <div className="oas-props-body">
      <h3>
        <span className={`oas-code oas-code-${responseTone(code)}`}>
          {responseWords(t, code)}
          <span className="oas-verb-http">{code}</span>
        </span>
      </h3>
      <p className="oas-desc">{resp.description || t('rawNoDescription')}</p>
      {carriedObjects.length > 0 ? (
        <p className="small">
          {t('rawContract.responseCarries')}{' '}
          {carriedObjects.map((r, i) => (
            <span key={r.name}>
              {i > 0 ? ', ' : ''}
              <button type="button" className="link-button" onClick={() => onPick(r.name)}>
                {objectTitle(t, schemas[r.name], r.name)}
              </button>
              {r.card === 'n' ? ` (${t('rawContract.listNode')})` : ''}
            </span>
          ))}
        </p>
      ) : resp.schema ? (
        <p className="small">
          {t('rawContract.responseCarries')} <SchemaWords schema={resp.schema} onPick={onPick} />
        </p>
      ) : (
        <p className="small muted">{t('rawContract.responseNothing')}</p>
      )}
    </div>
  )
}

/** Panneau de droite : les propriétés d'un objet, avec leurs descriptions. */
function ObjectPanel({
  detail,
  onPick,
  onOpenObject,
  highlight = '',
}: {
  detail: RawContractObject
  onPick: (name: string) => void
  onOpenObject: (file: string) => void
  /** Saisie du filtre : seules les propriétés qui y répondent restent (toutes si aucune
   * n'y répond, l'objet ayant été trouvé par son nom). */
  highlight?: string
}) {
  const { t } = useTranslation()
  const matching = detail.properties.filter((p) => matchesQuery(p.name, highlight) || matchesQuery(p.description, highlight))
  const filtered = matching.length > 0
  const shownProps = filtered ? matching : detail.properties
  const hidden = detail.properties.length - shownProps.length
  const choices = enumChoices(detail)
  return (
    <div className="oas-props-body">
      <h3>
        {objectTitle(t, detail, detail.name)}
        {choices.length > 0 ? <span className="pill oas-enum-pill">{t('rawContract.enumKind')}</span> : null}
      </h3>
      {detail.description ? (
        <OasDescription text={detail.description} label={detail.name} />
      ) : (
        <p className="small muted">{t('rawNoDescription')}</p>
      )}
      {detail.extends.length > 0 ? (
        <p className="small">
          {t('rawContract.extends')}{' '}
          {detail.extends.map((e, i) => (
            <span key={e}>
              {i > 0 ? ', ' : ''}
              <button type="button" className="link-button" onClick={() => onPick(e)}>
                {e}
              </button>
            </span>
          ))}
        </p>
      ) : null}
      {choices.length > 0 ? (
        <EnumChoices detail={detail} choices={choices} />
      ) : detail.properties.length === 0 ? (
        <p className="small">
          {t('rawContract.noProps')} <SchemaWords schema={detail.shape} onPick={onPick} />
        </p>
      ) : (
        <ul className="oas-prop-list">
          {shownProps.map((p) => (
            <li key={p.name} className={filtered ? 'oas-prop-match' : undefined}>
              <div>
                <strong className="mono">{p.name}</strong>{' '}
                <span className={`pill ${p.required ? 'oas-required' : ''}`}>
                  {p.required ? t('rawContract.required') : t('rawContract.optional')}
                </span>
              </div>
              <div className="small">
                <SchemaWords schema={p.schema} onPick={onPick} />
              </div>
              {p.description ? <div className="small muted oas-desc">{p.description}</div> : null}
            </li>
          ))}
        </ul>
      )}
      {hidden > 0 ? <p className="small muted">{t('rawContract.filterHidden', { count: hidden })}</p> : null}
      {detail.file ? (
        <button type="button" className="btn btn-sm" onClick={() => onOpenObject(detail.file)}>
          {t('rawContract.openSplit')}
        </button>
      ) : null}
    </div>
  )
}

/** Une énumération à droite (ticket 407d6b87, Gael : « quand c'est une enum affiche la
 * liste des choix ») : le type de ses valeurs quand le contrat le dit, puis tous ses
 * choix, avec la valeur et la description écrites dans le code. */
function EnumChoices({ detail, choices }: { detail: RawContractObject; choices: RawContractChoice[] }) {
  const { t } = useTranslation()
  const valueType = detail.shape.kind === 'type' ? detail.shape.type : ''
  return (
    <>
      <p className="small">
        {t('rawContract.enumCount', { count: choices.length })}
        {valueType
          ? ` ${t('rawContract.enumValues', {
              type: t(`rawContract.schema.type.${valueType}`, { defaultValue: valueType }),
            })}`
          : ''}
      </p>
      <ul className="oas-prop-list oas-choice-list" aria-label={t('rawContract.enumListLabel')}>
        {choices.map((c, i) => (
          <li key={`${i}:${c.name}`}>
            <strong className="mono">{c.name}</strong>
            {c.value !== undefined ? (
              <span className="small muted">
                {' = '}
                <span className="mono">{String(c.value)}</span>
              </span>
            ) : null}
            {c.description ? <div className="small muted oas-desc">{c.description}</div> : null}
          </li>
        ))}
      </ul>
    </>
  )
}

/** Valeurs d'une énumération montrées à côté d'une propriété qui la cite. */
const ENUM_PREVIEW = 5

/** Un schéma dit en mots : « une liste de Commande », « du texte », « un choix parmi… ». */
function SchemaWords({
  schema,
  onPick,
}: {
  schema: RawContractSchema
  /** Un objet cité : montré dans le panneau des propriétés. */
  onPick: (name: string) => void
}): ReactNode {
  const { t } = useTranslation()
  const contractSchemas = useContext(SchemasContext)
  switch (schema.kind) {
    case 'ref': {
      const target = contractSchemas[schema.name]
      // Une énumération n'est pas un objet (ticket 407d6b87) : la propriété dit son type,
      // « un choix dans la liste Format », et ses premières valeurs.
      const choices = enumChoices(target).map((c) => c.name)
      if (choices.length > 0)
        return (
          <>
            {t('rawContract.schema.enumNamed')}{' '}
            <button type="button" className="link-button" onClick={() => onPick(schema.name)}>
              {objectTitle(t, target, schema.name)}
            </button>
            {t('rawContract.schema.enumColon')}
            {choices.slice(0, ENUM_PREVIEW).join(', ')}
            {choices.length > ENUM_PREVIEW
              ? ` ${t('rawContract.schema.enumMore', { count: choices.length - ENUM_PREVIEW })}`
              : ''}
          </>
        )
      return (
        <>
          {target?.inline === 'list'
            ? t('rawContract.schema.listNamed')
            : t('rawContract.schema.objectNamed')}{' '}
          <button type="button" className="link-button" onClick={() => onPick(schema.name)}>
            {objectTitle(t, target, schema.name)}
          </button>
        </>
      )
    }
    case 'list':
      return (
        <>
          {t('rawContract.schema.listOf')} <SchemaWords schema={schema.of} onPick={onPick} />
        </>
      )
    case 'object':
      return schema.fields.length > 0
        ? t('rawContract.schema.objectFields', {
            fields: schema.fields.join(', '),
          })
        : t('rawContract.schema.object')
    case 'oneOf':
    case 'anyOf':
    case 'allOf':
      return (
        <>
          {t(`rawContract.schema.${schema.kind}`)}{' '}
          {schema.options.map((o, i) => (
            <span key={i}>
              {i > 0
                ? ` ${t(schema.kind === 'allOf' ? 'rawContract.schema.and' : 'rawContract.schema.or')} `
                : ''}
              <SchemaWords schema={o} onPick={onPick} />
            </span>
          ))}
        </>
      )
    default: {
      if (schema.enum && schema.enum.length > 0)
        return t('rawContract.schema.choice', {
          values: schema.enum.join(', '),
        })
      const fmt = schema.format ?? ''
      if (fmt === 'date' || fmt === 'date-time') return t(`rawContract.schema.${fmt}`)
      return t(`rawContract.schema.type.${schema.type || 'any'}`, {
        defaultValue: schema.type || t('rawContract.schema.type.any'),
      })
    }
  }
}

// OpenAPI écrit ses descriptions en CommonMark : le contrat Pincodes montrait ses titres,
// tableaux et gras en texte brut (Gael, 07/12/2026). Une phrase simple reste un paragraphe :
// l'éditeur Markdown (BlockNote, chargé à la demande) pèse lourd, on ne le sort que si le
// texte porte des marques Markdown.
const MARKDOWN_HINT = /\n|[*_`#|>]|\[[^\]]*\]\(|^\s*[-+]\s|^\s*\d+\.\s/m

function OasDescription({ text, label }: { text: string; label: string }) {
  if (!MARKDOWN_HINT.test(text)) return <p className="oas-desc">{text}</p>
  return (
    <div className="oas-desc oas-desc-md">
      <MarkdownView markdown={text} label={label} />
    </div>
  )
}
