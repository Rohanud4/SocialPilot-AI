# Private GitHub handoff

Target repository: `https://github.com/Rohanud4/socialops-ai.git`.

The original working copy has an existing remote and a tracked encrypted backup in committed history. An ignore rule alone cannot remove it. Create the collaboration repository from the clean bundle, which excludes this backup, its restore utility, original Git history and local runtime files. The original source, live databases and credentials stay in the existing working copy. The catalogue in the bundle omits a repeated contact number from its descriptions.

After reviewing the extracted files, verify that the GitHub repository is private and empty. In the extracted folder, review the files that Git will see:

```powershell
git init -b main
git remote add origin https://github.com/Rohanud4/socialops-ai.git
git status --short --untracked-files=all
git add --dry-run .
```

The repository owner can stage and commit the reviewed files after approval. If the destination already has history, review it before choosing how to combine the two. Avoid force pushing over an existing repository.

Each developer creates local environment files and a separate development database. Share access through repository invitations and approved secret storage. Never send the live database, transfer archive or keys with the source bundle.
