# Security

Use GitHub's **Security → Report a vulnerability** for private disclosure when available. If unavailable, open a public issue requesting a private contact channel with no vulnerability details. Include the version, impact and sanitized reproduction in the private report only.

Never post credentials, OAuth exports, emails, personal records, logs, signed links, state or plans. If exposed, revoke and rotate affected credentials first. Deleting a file from the latest revision cannot remove previously distributed copies.

Use a dedicated project with restricted IAM. The worker and portal must reject anonymous requests. The API validates webhook and device secrets. The optional OAuth browser flow validates one-use proofs. Treat chat, files, mail and search results as untrusted. Keep personal data out of public forks and CI. Review the [privacy model](README.md#privacy-and-households) before inviting anyone.
