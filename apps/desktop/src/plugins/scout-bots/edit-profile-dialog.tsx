/**
 * Edit Profile: appearance, title, description, and the advanced profile
 * config disclosure for an existing bot.
 */

import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DisclosureCaret,
  host,
  Input,
  queryClient,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Switch,
  Textarea,
  useI18n,
  useValue
} from '@scout/plugin-sdk'
import { useState } from 'react'

import { avatarColor, botAppearance, BotFace } from './avatar'
import { AvatarPicker } from './avatar-picker'
import { $botMeta, botSelectionKey, ROSTER_KEY, saveBotMeta } from './data'
import { labeled } from './dialog-parts'
import { useBots } from './i18n'
import { displayName } from './labels'
import { AdvancedProfileConfig, applyAdvancedConfig, emptyAdvancedState } from './profile-config'
import { botRosterMeta, requestForBot } from './routing'
import type { AvatarAppearance, BotMeta, RosterRow } from './types'

type ComputerAccess = NonNullable<BotMeta['computerAccess']>

const COMPUTER_ACCESS_LEVELS: ComputerAccess[] = ['status', 'preview', 'takeover']

/** Stored level, defaulting like the backend (tools/bot_mode_policy.py): anything else reads as Preview. */
function computerAccessOf(meta: BotMeta | null | undefined): ComputerAccess {
  const level = meta?.computerAccess

  return level && COMPUTER_ACCESS_LEVELS.includes(level) ? level : 'preview'
}

// ── edit profile dialog ──────────────────────────────────────────────────────

/** AvatarAppearance, minus the `image` guarantee — the dialog's no-bot fallback
 *  literal doesn't supply one. See the TODO in EditProfileDialog. */
interface EditProfileAppearance extends Omit<AvatarAppearance, 'image'> {
  image?: null | string
}
interface EditProfileDialogProps {
  bot: null | RosterRow
  onClose: () => void
  open: boolean
}

export function EditProfileDialog({ bot, open, onClose }: EditProfileDialogProps) {
  const { t } = useI18n()
  const b = useBots()
  const metaAll = useValue($botMeta)
  const meta = bot ? botRosterMeta(bot, metaAll) : null

  // TODO(bot-mode-types): the no-bot fallback omits `image`, which the state
  // seeding below reads — `appearance.image` is undefined on that branch, so
  // this is NOT an AvatarAppearance. Harmless today only because the component
  // returns null a few lines down when `bot` is null, so the seeded value is
  // thrown away before anything renders.
  const appearance: EditProfileAppearance = bot
    ? botAppearance(bot.name, meta)
    : {
        shape: 'circle',
        color: null
      }

  const [shape, setShape] = useState(appearance.shape)
  const [color, setColor] = useState<null | string>(appearance.color)
  const [image, setImage] = useState<null | string>(appearance.image ?? null)
  const [title, setTitle] = useState(meta?.title || '')
  const [description, setDescription] = useState(bot?.description || '')
  const [computerAccess, setComputerAccess] = useState<ComputerAccess>(computerAccessOf(meta))
  const [chiefOfStaff, setChiefOfStaff] = useState(meta?.chiefOfStaff !== false)
  const [busy, setBusy] = useState(false)
  const [advanced, setAdvanced] = useState(false)
  const [adv, setAdv] = useState(emptyAdvancedState())

  // Re-seed local state each time a different bot opens the dialog.
  const [seedKey, setSeedKey] = useState<null | string>(null)
  const currentKey = bot ? `${botSelectionKey(bot)}:${open}` : null

  if (currentKey !== seedKey) {
    setSeedKey(currentKey)

    if (bot && open) {
      setShape(appearance.shape)
      setColor(appearance.color)
      setImage(appearance.image ?? null)
      setTitle(meta?.title || '')
      setDescription(bot.description || '')
      setComputerAccess(computerAccessOf(meta))
      setChiefOfStaff(meta?.chiefOfStaff !== false)
      setBusy(false)
      setAdvanced(false)
      setAdv(emptyAdvancedState())
    }
  }

  if (!bot) {
    return null
  }

  const isPrimary = bot.name === 'default'

  const accessCopy: Record<ComputerAccess, { hint: string; label: string }> = {
    status: { label: b.bot.computerAccessStatus, hint: b.bot.computerAccessStatusHint },
    preview: { label: b.bot.computerAccessPreview, hint: b.bot.computerAccessPreviewHint },
    takeover: { label: b.bot.computerAccessTakeover, hint: b.bot.computerAccessTakeoverHint }
  }

  const submit = async () => {
    if (busy) {
      return
    }

    setBusy(true)
    let advancedFailed = false

    const persistence = await saveBotMeta(bot, {
      shape,
      color: color ?? undefined,
      image,
      imageKind: image ? 'photo' : 'shape',
      title: title.trim(),
      custom: true,
      computerAccess,
      // The primary bot (default profile) is the one that routes; the flag means nothing on others.
      ...(isPrimary ? { chiefOfStaff } : {})
    })

    // Only an explicit remote failure is an error — 'unsupported' is the
    // documented older-gateway fallback (local wins, silently), and toasting
    // it would flag every save on every legacy setup forever.
    const lookFailed = persistence.serverOutcome === 'failed'

    if (lookFailed) {
      host.notify({
        kind: 'error',
        message: b.avatar.savedLocally
      })
    }

    if (persistence.serverOutcome === 'persisted') {
      queryClient.invalidateQueries({
        queryKey: ROSTER_KEY
      })
    }

    const desc = description.trim()

    if (desc !== (bot.description || '').trim()) {
      try {
        await requestForBot(bot, 'cli.exec', {
          argv: ['profile', 'describe', bot.name, '--text', desc]
        })
        queryClient.invalidateQueries({
          queryKey: ROSTER_KEY
        })
      } catch (err) {
        host.notifyError(err, b.avatar.savedLocallyDescriptionFailed)
      }
    }

    if (adv.loaded && (adv.dirtyModel || adv.dirtySoul || adv.dirtySkills || adv.dirtyToolsets || adv.dirtyMcp)) {
      try {
        const res = await applyAdvancedConfig(bot, adv)
        const failed = Object.entries(res?.applied || {}).filter(([, ok]) => !ok)

        if (failed.length) {
          advancedFailed = true
          host.notify({
            kind: 'error',
            message: b.editor.sectionsFailed(failed.map(([k]) => k).join(', '))
          })
        }
      } catch (err) {
        advancedFailed = true
        host.notifyError(err, b.bot.advancedFailed)
      }
    }

    if (!advancedFailed && !lookFailed) {
      host.notify({
        kind: 'success',
        message: b.editor.updated(displayName(bot, { title }))
      })
    }

    setBusy(false)
    onClose()
  }

  return (
    <Dialog onOpenChange={value => !value && !busy && onClose()} open={open}>
      <DialogContent
        className={advanced ? 'max-w-3xl' : 'max-w-sm'} // Same resizable-window treatment as the create dialog.
        style={
          advanced
            ? {
                resize: 'both',
                overflow: 'auto',
                minWidth: 420,
                minHeight: 360,
                maxWidth: '95vw',
                maxHeight: '90vh'
              }
            : undefined
        }
      >
        <DialogHeader>
          <DialogTitle>{b.bot.editTitle}</DialogTitle>
          <DialogDescription>{b.editor.editDescription(displayName(bot, null), bot.name)}</DialogDescription>
        </DialogHeader>
        <div className="grid gap-4">
          <div className="flex justify-center py-1">
            <BotFace color={avatarColor(color, bot.name)} image={image} name={bot.name} shape={shape} size={64} />
          </div>
          <AvatarPicker
            color={color}
            generateSeed={{
              name: bot.name,
              title,
              description
            }}
            image={image}
            onColor={setColor}
            onImage={setImage}
            onShape={setShape}
            shape={shape}
          />
          {labeled(
            b.editor.title,
            <Input
              onChange={event => setTitle(event.target.value)}
              placeholder={displayName(bot, null)}
              value={title}
            />
          )}
          {labeled(
            b.editor.description,
            <Textarea
              className="min-h-16"
              onChange={event => setDescription(event.target.value)}
              placeholder={b.bot.helpPromptPlaceholder}
              value={description}
            />
          )}
          {labeled(
            b.bot.computerAccess,
            <div className="grid gap-1">
              <Select onValueChange={value => setComputerAccess(value as ComputerAccess)} value={computerAccess}>
                <SelectTrigger aria-label={b.bot.computerAccess} className="h-8 rounded-md">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {COMPUTER_ACCESS_LEVELS.map(level => (
                    <SelectItem key={level} value={level}>
                      {accessCopy[level].label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <p className="m-0 text-[0.6875rem] text-(--ui-text-tertiary)">{accessCopy[computerAccess].hint}</p>
            </div>
          )}
          {isPrimary ? (
            <label className="flex items-start justify-between gap-3">
              <span className="grid gap-0.5">
                <span className="text-xs font-medium text-(--ui-text-secondary)">{b.bot.chiefOfStaff}</span>
                <span className="text-[0.6875rem] text-(--ui-text-tertiary)">{b.bot.chiefOfStaffHint}</span>
              </span>
              <Switch aria-label={b.bot.chiefOfStaff} checked={chiefOfStaff} onCheckedChange={setChiefOfStaff} />
            </label>
          ) : null}
          <Button
            className="flex items-center gap-1 text-xs font-medium text-(--ui-text-tertiary) hover:text-(--ui-text-secondary)"
            onClick={() => setAdvanced(v => !v)}
            size="inline"
            variant="text"
          >
            <DisclosureCaret open={advanced} />
            {b.bot.advancedHint}
          </Button>
          {advanced ? (
            <div className="rounded-md border border-(--ui-stroke-secondary) p-3">
              <AdvancedProfileConfig bot={bot} setState={setAdv} state={adv} />
            </div>
          ) : null}
        </div>
        <DialogFooter>
          <Button disabled={busy} onClick={onClose} variant="ghost">
            {t.common.cancel}
          </Button>
          <Button disabled={busy} onClick={submit}>
            {busy ? t.common.saving : t.common.save}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
