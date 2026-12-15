"use client"

import * as React from "react"

import { CopyButton } from "@/components/job-bits"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { cn } from "@/lib/utils"

// One question and answer with a COPY button. With `onSave` the answer is editable and saves when
// you click away, like the original UI. Amber cards need your review before you paste them.
export function AnswerCard({
  question,
  answer,
  needsReview,
  badges,
  note,
  action,
  onSave,
  onApprove,
  approveLabel = "Approve",
  copyProps,
  copied,
  className,
}: {
  question: React.ReactNode
  answer: string
  needsReview?: boolean
  badges?: React.ReactNode
  note?: React.ReactNode
  action?: React.ReactNode
  onSave?: (text: string) => Promise<void> | void
  onApprove?: (liveText: string) => Promise<void> | void
  approveLabel?: string
  copyProps?: Partial<React.ComponentProps<typeof CopyButton>>
  copied?: boolean
  className?: string
}) {
  const [text, setText] = React.useState(answer)
  const [approving, setApproving] = React.useState(false)
  // Take a fresh value from the server unless the user is mid-edit or saving.
  const editing = React.useRef(false)
  const skipNextBlur = React.useRef(false)
  React.useEffect(() => {
    if (!editing.current) setText(answer)
  }, [answer])

  const handleApprove = async () => {
    if (!onApprove || approving) return
    setApproving(true)
    editing.current = true
    try {
      await onApprove(text)
    } catch {
    } finally {
      editing.current = false
      skipNextBlur.current = false
      setApproving(false)
    }
  }

  return (
    <div
      className={cn(
        "flex flex-col gap-2 rounded-xl border p-3.5",
        needsReview ? "border-warning/40 bg-warning/5" : copied ? "border-mint/30 bg-accent/30" : "bg-background/40",
        className
      )}
    >
      <div className="flex items-start justify-between gap-2.5">
        <div className="flex flex-wrap items-center gap-1.5 font-semibold">
          {needsReview && <Badge variant="warning">NEEDS REVIEW</Badge>}
          <span>{question}</span>
          {badges}
          {copied && <span className="font-mono text-[11px] font-normal text-mint">✓ copied</span>}
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {onApprove && needsReview && (
            <Button
              type="button"
              size="xs"
              variant="outline"
              disabled={approving}
              onMouseDown={(e) => {
                // Prevent textarea blur from firing a racing PATCH right before approve sends live text.
                e.preventDefault()
                skipNextBlur.current = true
              }}
              onClick={handleApprove}
            >
              {approving ? "Approving…" : approveLabel}
            </Button>
          )}
          {action}
          <CopyButton text={() => text} {...copyProps} />
        </div>
      </div>
      {note && <div className="text-sm text-warning">{note}</div>}
      {onSave ? (
        <Textarea
          aria-label="Answer"
          value={text}
          onFocus={() => {
            editing.current = true
          }}
          onChange={(e) => setText(e.target.value)}
          onBlur={async () => {
            if (skipNextBlur.current) {
              skipNextBlur.current = false
              return
            }
            if (text === answer) {
              editing.current = false
              return
            }
            try {
              await onSave(text)
            } catch {
            } finally {
              editing.current = false
            }
          }}
          className="min-h-0 resize-none border-transparent bg-transparent px-0 py-0 text-[0.95rem] dark:bg-transparent focus-visible:border-ring focus-visible:px-2 focus-visible:py-1.5"
        />
      ) : (
        <div className="whitespace-pre-wrap text-foreground/85">{text}</div>
      )}
    </div>
  )
}
