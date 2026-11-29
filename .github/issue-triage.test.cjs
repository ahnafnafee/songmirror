const assert = require('node:assert/strict')
const { test } = require('node:test')
const { handle, planMaintenance } = require('./issue-triage.cjs')

const now = Date.parse('2026-07-01T00:00:00Z')
const oldIssue = {
  number: 42, state: 'open', labels: [], user: { type: 'User' },
  title: 'Bug: Spotify sync fails', updated_at: '2026-04-01T00:00:00Z',
}

test('older open issues receive category labels and stale in one update', () => {
  assert.deepEqual(planMaintenance(oldIssue, now), ['bug', 'provider: Spotify', 'area: sync', 'stale'])
  for (const exempt of [
    { assignees: [{ login: 'maintainer' }] },
    { milestone: { title: 'next' } },
    { labels: [{ name: 'keep-open' }] },
    { title: 'Security issue in Spotify' },
    { updated_at: '2026-06-30T00:00:00Z' },
  ]) {
    assert.ok(!planMaintenance({ ...oldIssue, ...exempt }, now).includes('stale'))
  }
  assert.deepEqual(planMaintenance({ ...oldIssue, pull_request: {} }, now), [])
  assert.deepEqual(planMaintenance({ ...oldIssue, state: 'closed' }, now), [])
})

test('bulk maintenance previews without writes and refreshes candidates before applying labels', async () => {
  const writes = []
  const github = {
    paginate: {
      async *iterator(_method, params) {
        assert.equal(params.state, 'open')
        assert.equal(params.direction, 'asc')
        yield { data: [oldIssue] }
      },
    },
    rest: { issues: {
      get: async () => ({ data: { ...oldIssue, updated_at: new Date().toISOString() } }),
      getLabel: async () => ({}),
      addLabels: async ({ labels }) => { writes.push(labels) },
    } },
  }
  const args = {
    github,
    context: {
      repo: { owner: 'example', repo: 'songmirror' }, eventName: 'workflow_dispatch',
      payload: { inputs: { issue_number: '0', dry_run: 'true' } },
    },
    core: { info() {} },
  }
  await handle(args)
  assert.deepEqual(writes, [])
  args.context.payload.inputs.dry_run = 'false'
  await handle(args)
  assert.deepEqual(writes, [['bug', 'provider: Spotify', 'area: sync']])
})

test('a human issue comment clears stale without posting or adding labels', async () => {
  const removals = []
  const args = {
    github: { rest: { issues: {
      get: async () => ({ data: { ...oldIssue, labels: [{ name: 'stale' }] } }),
      removeLabel: async ({ name }) => { removals.push(name) },
    } } },
    context: {
      repo: { owner: 'example', repo: 'songmirror' }, eventName: 'issue_comment',
      payload: { issue: { number: 42 }, comment: { user: { type: 'Bot' } } },
    },
  }
  await handle(args)
  assert.deepEqual(removals, [])
  args.context.payload.comment.user.type = 'User'
  await handle(args)
  assert.deepEqual(removals, ['stale'])
})
