import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ThemeDetail, ThemeElement, ThemeLocalDocument } from '../apiClient'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { DialogFoot, DialogForm } from '../documentation/dialogs'
import { DOCUMENTATION_QUERY } from '../documentation/paths'
import { errorMessages } from '../errors'
import { THEMES_QUERY } from './paths'

// Fenêtres du menu « Thèmes » (ticket eae7f3df) : créer un thème, modifier son label et sa
// description, le supprimer, retirer un élément, supprimer un document local. Chaque
// écriture va dans le brouillon ; un refus du serveur s'affiche dans la fenêtre, qui reste
// ouverte. Chaque confirmation dit ce qui part et ce qui reste : on ne supprime jamais un
// élément référencé depuis un thème.

/** Ce qu'une écriture sur un thème fait relire : les thèmes, le brouillon, et l'arborescence
 *  de la Documentation, qui montre les thèmes en répertoires thématiques (ticket 5c0bd047). */
const INVALIDATED = [THEMES_QUERY, 'draft', 'draftChanges', DOCUMENTATION_QUERY]

export function useThemesRefresh(): () => Promise<unknown> {
  const queryClient = useQueryClient()
  return () => Promise.all(INVALIDATED.map((key) => queryClient.invalidateQueries({ queryKey: [key] })))
}

interface Where {
  spaceId: string
  branchId: string
}

export function DescriptionField({ id, value, onChange }: { id: string; value: string; onChange: (value: string) => void }) {
  const { t } = useTranslation()
  return (
    <div className="field">
      <label className="field-label" htmlFor={id}>
        {t('themeFieldDescription')}
      </label>
      <textarea id={id} className="textarea" rows={4} value={value} onChange={(e) => onChange(e.target.value)} />
      <span className="field-hint">{t('themeDescriptionHint')}</span>
    </div>
  )
}

/** Un nouveau thème : son label, d'où vient son slug (modifiable avant de valider), et sa
 *  description. Valider ouvre le thème. */
export function NewThemeDialog({
  spaceId,
  branchId,
  onClose,
  onCreated,
}: Where & { onClose: () => void; onCreated: (theme: ThemeDetail) => void }) {
  const { t } = useTranslation()
  const refresh = useThemesRefresh()
  const names = useLabelSlug()
  const [description, setDescription] = useState('')
  const create = useMutation({
    mutationFn: () =>
      api.createTheme(spaceId, branchId, { slug: names.finalSlug, label: names.label.trim(), description: description.trim() }),
    onSuccess: async (created) => {
      await refresh()
      onCreated(created)
    },
  })
  return (
    <DialogForm title={t('themeNewTitle')} onClose={onClose} onSubmit={() => create.mutate()}>
      <LabelSlugFields idPrefix="theme-new" state={names} labelText={t('themeFieldLabel')} slugText={t('themeFieldSlug')} />
      <DescriptionField id="theme-new-description" value={description} onChange={setDescription} />
      <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
      <DialogFoot
        busy={create.isPending}
        busyText={t('themeCreating')}
        submitText={t('themeCreate')}
        disabled={!names.label.trim() || !names.finalSlug}
        onClose={onClose}
      />
    </DialogForm>
  )
}

/** Le label et la description ; le slug — donc le répertoire du thème — ne change pas. */
export function EditThemeDialog({
  spaceId,
  branchId,
  theme,
  onClose,
}: Where & { theme: ThemeDetail; onClose: () => void }) {
  const { t } = useTranslation()
  const refresh = useThemesRefresh()
  const [label, setLabel] = useState(theme.label)
  const [description, setDescription] = useState(theme.description)
  const save = useMutation({
    mutationFn: () => api.updateTheme(spaceId, branchId, theme.slug, { label: label.trim(), description: description.trim() }),
    onSuccess: async () => {
      await refresh()
      onClose()
    },
  })
  return (
    <DialogForm title={t('themeEditTitle')} onClose={onClose} onSubmit={() => save.mutate()}>
      <div className="field">
        <label className="field-label" htmlFor="theme-edit-label">
          {t('themeFieldLabel')}
        </label>
        <input id="theme-edit-label" className="input" value={label} onChange={(e) => setLabel(e.target.value)} autoFocus />
        <span className="field-hint">{t('themeSlugFixedHint', { slug: theme.slug })}</span>
      </div>
      <DescriptionField id="theme-edit-description" value={description} onChange={setDescription} />
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      <DialogFoot
        busy={save.isPending}
        busyText={t('themeSaving')}
        submitText={t('save')}
        disabled={!label.trim()}
        onClose={onClose}
      />
    </DialogForm>
  )
}

/**
 * Supprimer un thème : la confirmation dit que les éléments référencés ne sont pas
 * touchés et que les documents locaux partent avec lui. `theme` absent : un thème qu'on
 * n'a pas su lire (manifeste absent ou illisible), qu'on ne peut que supprimer.
 */
export function DeleteThemeDialog({
  spaceId,
  branchId,
  slug,
  theme,
  onClose,
  onDeleted,
}: Where & { slug: string; theme: ThemeDetail | null; onClose: () => void; onDeleted: () => void }) {
  const { t } = useTranslation()
  const refresh = useThemesRefresh()
  const remove = useMutation({
    mutationFn: () => api.deleteTheme(spaceId, branchId, slug),
    onSuccess: async () => {
      // On quitte le thème avant la relecture : on ne relit pas un absent.
      onDeleted()
      await refresh()
    },
  })
  const documents = theme?.documents.length ?? 0
  return (
    <DialogForm title={t('themeDeleteTitle')} onClose={onClose} onSubmit={() => remove.mutate()}>
      <p>{theme ? t('themeDeleteText', { label: theme.label }) : t('themeDeleteUnreadableText', { slug })}</p>
      <p className="info-note">{t('themeDeleteKeepsOriginals')}</p>
      {documents > 0 ? <p className="carto-model-warn">{t('themeDeleteLocalDocuments', { count: documents })}</p> : null}
      {theme ? null : <p className="carto-model-warn">{t('themeDeleteUnreadableDocuments')}</p>}
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
      <DialogFoot busy={remove.isPending} busyText={t('themeDeleting')} submitText={t('themeDelete')} danger onClose={onClose} />
    </DialogForm>
  )
}

/** « Retirer du thème » : la référence part, jamais l'élément — la confirmation le dit. */
export function RemoveElementDialog({
  spaceId,
  branchId,
  theme,
  element,
  onClose,
}: Where & { theme: ThemeDetail; element: ThemeElement; onClose: () => void }) {
  const { t } = useTranslation()
  const refresh = useThemesRefresh()
  const remove = useMutation({
    mutationFn: () => api.removeThemeReference(spaceId, branchId, theme.slug, element),
    onSuccess: async () => {
      await refresh()
      onClose()
    },
  })
  const title = element.title || element.id
  return (
    <DialogForm title={t('themeRemoveTitle')} onClose={onClose} onSubmit={() => remove.mutate()}>
      {element.exists === false ? (
        <p>{t('themeRemoveBrokenText', { id: element.id, theme: theme.label })}</p>
      ) : (
        <>
          <p>{t('themeRemoveText', { title, theme: theme.label })}</p>
          <p className="info-note">{t('themeRemoveKeepsOriginal')}</p>
        </>
      )}
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
      <DialogFoot busy={remove.isPending} busyText={t('themeRemoving')} submitText={t('themeRemove')} onClose={onClose} />
    </DialogForm>
  )
}

/** Un document local n'existe que dans son thème : le retirer le supprime, et la
 *  confirmation le dit. */
export function RemoveLocalDocumentDialog({
  spaceId,
  branchId,
  theme,
  document,
  onClose,
  onDeleted,
}: Where & { theme: ThemeDetail; document: ThemeLocalDocument; onClose: () => void; onDeleted: () => void }) {
  const { t } = useTranslation()
  const refresh = useThemesRefresh()
  const remove = useMutation({
    mutationFn: () => api.deleteThemeLocalDocument(spaceId, branchId, theme.slug, document.slug),
    onSuccess: async () => {
      onDeleted()
      await refresh()
    },
  })
  return (
    <DialogForm title={t('themeRemoveTitle')} onClose={onClose} onSubmit={() => remove.mutate()}>
      <p>{t('themeRemoveLocalText', { title: document.title, theme: theme.label })}</p>
      <p className="carto-model-warn">{t('themeRemoveLocalDeletes')}</p>
      <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
      <DialogFoot
        busy={remove.isPending}
        busyText={t('themeDeleting')}
        submitText={t('themeRemoveLocalSubmit')}
        danger
        onClose={onClose}
      />
    </DialogForm>
  )
}
