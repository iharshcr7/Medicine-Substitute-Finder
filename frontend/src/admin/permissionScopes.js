// Every stage of the intended RAG workflow that a licence must cover.
export const PERMISSION_SCOPES = [
  ['storage', 'Store the document'],
  ['extraction', 'Extract document text'],
  ['normalization', 'Normalize document content'],
  ['chunking', 'Create derived chunks'],
  ['indexing', 'Index chunks for retrieval'],
  ['retrieval', 'Retrieve content for application users'],
  ['intended_use', 'Use in the intended RAG application'],
]

export const PERMISSION_SCOPE_NAMES = PERMISSION_SCOPES.map(([name]) => name)
