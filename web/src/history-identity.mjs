// A history row represents one listing workspace, not a product name or photo.
// First save uses the draft UUID, so a restored draft or interrupted response
// cannot silently create another row for the same workspace.
export function prepareHistorySave({ data, activeId, draftId, history, details, studio }) {
  const id = activeId ?? draftId ?? crypto.randomUUID();
  const previous = history.find(item => item.id === id);
  const saved = {
    ...data,
    id,
    createdAt: previous?.createdAt ?? Date.now(),
    featureText: data.features.join('\n'),
    details,
    hasImage: true,
    hasStudio: !!studio,
  };
  // Initial creation and an interrupted draft save are safe to retry by UUID.
  // An explicitly opened listing must exist (no resurrection of deleted rows).
  const suffix = `/${id}/with-photos${activeId ? '' : '?create_if_missing=true'}`;
  return { saved, suffix, completedDraft: activeId ? null : draftId };
}

export function replaceHistoryRecord(items, saved) {
  return items.some(item => item.id === saved.id)
    ? items.map(item => item.id === saved.id ? saved : item)
    : [saved, ...items];
}
