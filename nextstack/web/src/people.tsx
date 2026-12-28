import { useRef, useState } from 'react'
import { write } from './api'
import { Picker } from './choice'
import { Dialog } from './dialog'
import { AskName, Menu } from './menu'

/** invited is false for a person who has tasks and no account yet. */
export type Person = { id: string; name: string; invited: boolean }
type Run = (operation: () => Promise<unknown>) => unknown

/** Name a person who has not joined yet. Tasks can be given at once, the account is linked later. */
export function AddPerson({ path, run }: { path: string; run: Run }) {
  const [asking, setAsking] = useState(false)
  return (
    <>
      <button type="button" className="add-person" onClick={() => setAsking(true)}>
        + Add a person
      </button>
      {asking && (
        <AskName
          title="Add a person"
          max={80}
          close={() => setAsking(false)}
          save={name => {
            const id = crypto.randomUUID()
            run(() => write(path + '/people', { id, name }))
          }}
        />
      )}
    </>
  )
}

/** Rename, link to a member or remove a person without an account. */
export function PersonMenu({
  path,
  person,
  people,
  run,
}: {
  path: string
  person: Person
  people: Person[]
  run: Run
}) {
  const button = useRef<HTMLButtonElement>(null)
  const [open, setOpen] = useState<'' | 'menu' | 'rename' | 'link' | 'remove'>('')
  const [member, setMember] = useState('')
  const members = people.filter(item => item.invited)
  const own = path + '/people/' + encodeURIComponent(person.id)
  const close = () => setOpen('')
  return (
    <>
      <button
        type="button"
        className="person-menu"
        ref={button}
        aria-label={person.name + ': options'}
        aria-haspopup="menu"
        aria-expanded={open === 'menu'}
        onClick={() => setOpen(open ? '' : 'menu')}
      >
        ⋯
      </button>
      {open === 'menu' && (
        <Menu
          anchor={button.current!}
          label={person.name}
          close={close}
          items={[
            { label: 'Link to a member…', run: () => setOpen('link') },
            { label: 'Rename…', run: () => setOpen('rename') },
            null,
            { label: 'Remove…', run: () => setOpen('remove') },
          ]}
        />
      )}
      {open === 'rename' && (
        <AskName
          title="Rename"
          value={person.name}
          max={80}
          close={close}
          save={name => run(() => write(own, { name }, 'PATCH'))}
        />
      )}
      {open === 'link' && (
        <Dialog className="small-dialog" label="Link to a member" close={close}>
          <h2>Who is {person.name}?</h2>
          <p>All tasks of {person.name} go to this member.</p>
          <div className="actions">
            <Picker
              label="Member"
              value={member}
              change={setMember}
              placeholder="Choose a member"
              options={members.map(item => ({ value: item.id, label: item.name }))}
            />
            <button
              type="button"
              disabled={!member}
              onClick={() => {
                close()
                run(() => write(own + '/link', { member }))
              }}
            >
              Link
            </button>
          </div>
        </Dialog>
      )}
      {open === 'remove' && (
        <Dialog className="small-dialog" label="Remove person" close={close}>
          <h2>Remove {person.name}?</h2>
          <p>The tasks stay and keep the name.</p>
          <div className="actions">
            <button
              type="button"
              onClick={() => {
                close()
                run(() => write(own, {}, 'DELETE'))
              }}
            >
              Remove
            </button>
            <button type="button" onClick={close}>
              Cancel
            </button>
          </div>
        </Dialog>
      )}
    </>
  )
}
