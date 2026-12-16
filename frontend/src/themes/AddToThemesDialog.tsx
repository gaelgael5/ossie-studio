import { type ReactNode, useState } from 'react'
import { createPortal } from 'react-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ThemeMembership, ThemeReference } from '../apiClient'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import { DialogFoot, DialogForm } from '../documentation/dialogs'
import { errorMessages } from '../errors'
import { asciiLower } from '../slug'
import { DescriptionField, useThemesRefresh } from './dialogs'
import { THEMES_QUERY } from './paths'
import { useSpaceCapabilities } from '../spaceCapabilities'

// « Ajouter dans un thème » depuis un élément (ticket c3b4d25d). Gael : « Sur les documents
// qui sont dans les espaces, sur le bouton … avoir un nouveau menu "Ajouter dans un thème".
// On peut ajouter un document dans plusieurs thèmes. »
// La fenêtre part de l'élément : tous les thèmes, une recherche, des cases à cocher. Les
// thèmes qui contiennent déjà l'élément sont cochés ; en décocher un l'en retire — le lien
// seulement, jamais l'original, comme « Retirer du thème ». Rien n'est écrit avant de
// valider, et le bouton de validation dit ce qui va changer. Un nouveau thème se crée
// d'ici : il reçoit directement l'élément. Sans aucun thème, la fenêtre s'ouvre sur la
// création.

/** Tous les mots cherchés se lisent dans le label, la description ou le slug (la règle
 *  du filtre de la liste des thèmes). */
function matches(theme: ThemeMembership, text: string): boolean {
  const words = asciiLower(text).split(/\s+/).filter(Boolean)
  const haystack = asciiLower(`${theme.label} ${theme.description} ${theme.slug}`)
  return words.every((word) => haystack.includes(word))
}

/** Ce que la validation va faire, dit sur le bouton. */
function submitText(t: ReturnType<typeof useTranslation>['t'], added: number, removed: number): string {
  if (added > 0 && removed > 0) {
    return t('themePickSubmitBoth', {
      add: t('themePickSubmitAdd', { count: added }),
      remove: t('themePickSubmitAlsoRemove', { count: removed }),
    })
  }
  if (removed > 0) return t('themePickSubmitRemove', { count: removed })
  if (added > 0) return t('themePickSubmitAdd', { count: added })
  return t('themePickSubmitNone')
}

export function AddToThemesDialog({
  spaceId,
  branchId,
  reference,
  title,
  onClose,
}: {
  spaceId: string
  branchId: string
  /** L'élément : son type de document et son identité. */
  reference: ThemeReference
  /** Le nom de l'élément, tel que son écran le montre. */
  title: string
  onClose: () => void
}) {
  const { t } = useTranslation()
  const refresh = useThemesRefresh()
  const list = useQuery({
    queryKey: [THEMES_QUERY, 'appartenances', spaceId, branchId, reference.type, reference.id],
    queryFn: () => api.getThemeMemberships(spaceId, branchId, reference),
    // Rien n'est gardé d'une ouverture à l'autre : la fenêtre rouverte relit où est
    // l'élément, elle ne montre jamais des cases d'avant.
    gcTime: 0,
  })
  const themes = list.data?.themes ?? []
  // Ce que la personne a coché ou décoché, par slug ; le reste est tel que le serveur le dit.
  const [changes, setChanges] = useState<ReadonlyMap<string, boolean>>(new Map())
  const [text, setText] = useState('')
  // null : la fenêtre décide — sans aucun thème, elle s'ouvre sur la création.
  const [creating, setCreating] = useState<boolean | null>(null)
  const names = useLabelSlug()
  const [description, setDescription] = useState('')
  const [created, setCreated] = useState('')

  const empty = list.isSuccess && themes.length === 0
  const showCreate = creating ?? empty
  const wanted = (theme: ThemeMembership) => changes.get(theme.slug) ?? theme.contains
  const added = themes.filter((theme) => !theme.contains && wanted(theme)).length
  const removed = themes.filter((theme) => theme.contains && !wanted(theme)).length
  const toggle = (theme: ThemeMembership) =>
    setChanges((current) => {
      const next = new Map(current)
      const value = !(current.get(theme.slug) ?? theme.contains)
      if (value === theme.contains) next.delete(theme.slug)
      else next.set(theme.slug, value)
      return next
    })

  const save = useMutation({
    mutationFn: () =>
      api.setThemeMemberships(
        spaceId,
        branchId,
        reference,
        themes.filter(wanted).map((theme) => theme.slug),
      ),
    onSuccess: async () => {
      await refresh()
      onClose()
    },
  })
  // Le nouveau thème reçoit directement l'élément : créé, puis l'élément y est ajouté. Ce
  // qui est coché par ailleurs reste en attente de la validation.
  const backToList = async () => {
    await refresh()
    setCreating(false)
    names.reset()
    setDescription('')
  }
  const create = useMutation({
    mutationFn: async () => {
      const theme = await api.createTheme(spaceId, branchId, {
        slug: names.finalSlug,
        label: names.label.trim(),
        description: description.trim(),
      })
      try {
        await api.addThemeReferences(spaceId, branchId, theme.slug, [reference])
      } catch (error) {
        // Le thème existe, sans l'élément : la liste le montre, décoché, avec le refus.
        await backToList()
        throw error
      }
      return theme
    },
    onSuccess: async (theme) => {
      await backToList()
      setCreated(theme.label)
    },
  })

  const dialogTitle = t('themePickTitle', { title })
  if (showCreate) {
    // Annuler la création ramène à la liste ; sans aucun thème, il n'y a que la fenêtre à fermer.
    const leave = empty ? onClose : () => setCreating(false)
    return (
      <DialogForm title={dialogTitle} onClose={leave} onSubmit={() => create.mutate()}>
        <p className={empty ? 'info-note' : 'muted small theme-add-intro'}>
          {t(empty ? 'themePickNoTheme' : 'themePickNewIntro', { title })}
        </p>
        <LabelSlugFields idPrefix="theme-pick-new" state={names} labelText={t('themeFieldLabel')} slugText={t('themeFieldSlug')} />
        <DescriptionField id="theme-pick-new-description" value={description} onChange={setDescription} />
        <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
        <DialogFoot
          busy={create.isPending}
          busyText={t('themeCreating')}
          submitText={t('themePickCreate')}
          disabled={!names.label.trim() || !names.finalSlug}
          onClose={leave}
        />
      </DialogForm>
    )
  }

  const shown = themes.filter((theme) => matches(theme, text))
  return (
    <DialogForm title={dialogTitle} onClose={onClose} onSubmit={() => save.mutate()}>
      <p className="muted small theme-add-intro">{t('themePickIntro')}</p>
      <div className="row theme-pick-bar">
        <input
          type="search"
          className="input"
          aria-label={t('themePickSearch')}
          placeholder={t('themePickSearch')}
          value={text}
          onChange={(e) => setText(e.target.value)}
          // Entrée dans la recherche ne valide pas : on valide par le bouton.
          onKeyDown={(e) => {
            if (e.key === 'Enter') e.preventDefault()
          }}
          autoFocus
        />
        <button
          type="button"
          className="btn"
          onClick={() => {
            create.reset()
            setCreating(true)
          }}
        >
          {t('themeNew')}
        </button>
      </div>
      <div className="theme-pick-list" role="group" aria-label={t('themePickList')} aria-busy={list.isFetching}>
        {list.isLoading ? <p className="muted">{t('loading')}</p> : null}
        {list.isSuccess && shown.length === 0 ? <p className="empty-note">{t('themePickNoMatch')}</p> : null}
        <ul className="theme-add-list">
          {shown.map((theme) => {
            const on = wanted(theme)
            return (
              <li key={theme.slug}>
                <label className="theme-add-row" title={theme.description || undefined}>
                  <input type="checkbox" checked={on} onChange={() => toggle(theme)} />
                  <span className="theme-add-title">{theme.label}</span>
                  <span className="mono muted small theme-add-id">{theme.slug}</span>
                  {on !== theme.contains ? (
                    <span className="badge badge-muted">{t(on ? 'themePickWillAdd' : 'themePickWillRemove')}</span>
                  ) : null}
                </label>
              </li>
            )
          })}
        </ul>
      </div>
      {created ? (
        <p className="muted small theme-add-count" role="status">
          {t('themePickCreated', { label: created, title })}
        </p>
      ) : null}
      {removed > 0 ? <p className="info-note">{t('themeRemoveKeepsOriginal')}</p> : null}
      <ErrorList
        messages={[list.error, create.error, save.error].flatMap((error) => (error ? errorMessages(t, error) : []))}
      />
      <div className="row modal-foot">
        <button type="button" className="btn" onClick={onClose}>
          {/* Rien en attente : il n'y a rien à annuler, on ferme. */}
          {t(added + removed > 0 ? 'cancelEdit' : 'close')}
        </button>
        <BusyButton
          type="submit"
          className="btn btn-primary"
          busy={save.isPending}
          busyText={t('themeSaving')}
          disabled={added + removed === 0}
        >
          {submitText(t, added, removed)}
        </BusyButton>
      </div>
    </DialogForm>
  )
}

/** Le droit de ranger un élément dans un thème : sans lui, l'entrée n'est pas montrée. */
export function useCanEditThemes(spaceId?: string): boolean {
  return useSpaceCapabilities(spaceId).can('themes:write')
}

export interface AddToThemes {
  /** Ouvre la fenêtre sur un élément. Null sans le droit d'écrire les thèmes : l'écran
   *  ne montre alors pas l'entrée. */
  open: ((reference: ThemeReference, title: string) => void) | null
  /** La fenêtre quand elle est ouverte ; à rendre une fois, n'importe où dans l'écran. */
  dialog: ReactNode
}

/**
 * « Ajouter dans un thème » pour un écran : de quoi ouvrir la fenêtre sur un de ses
 * éléments, et la fenêtre. Elle est rendue hors de l'arbre de l'écran (au bout du
 * document) : une barre d'actions ou le pied d'une vignette ne la contraignent pas.
 */
export function useAddToThemes(spaceId: string, branchId: string): AddToThemes {
  const allowed = useCanEditThemes(spaceId)
  const [target, setTarget] = useState<{ reference: ThemeReference; title: string } | null>(null)
  return {
    open: allowed ? (reference, title) => setTarget({ reference: { type: reference.type, id: reference.id }, title }) : null,
    dialog:
      allowed && target
        ? createPortal(
            <AddToThemesDialog
              spaceId={spaceId}
              branchId={branchId}
              reference={target.reference}
              title={target.title}
              onClose={() => setTarget(null)}
            />,
            document.body,
          )
        : null,
  }
}

/**
 * L'entrée « Ajouter dans un thème » d'un élément, pour une barre d'actions : un bouton
 * et sa fenêtre. Ne rend rien sans le droit d'écrire les thèmes.
 */
export function AddToThemesEntry({
  spaceId,
  branchId,
  reference,
  title,
  className = 'btn',
}: {
  spaceId: string
  branchId: string
  reference: ThemeReference
  title: string
  className?: string
}) {
  const { t } = useTranslation()
  const { open, dialog } = useAddToThemes(spaceId, branchId)
  if (!open) return null
  return (
    <>
      <button type="button" className={className} onClick={() => open(reference, title)}>
        {t('themeAddToThemes')}
      </button>
      {dialog}
    </>
  )
}
