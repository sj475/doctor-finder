# Put Doctor Finder V5 on GitHub (Windows-friendly steps)

This publishes the static website with GitHub Pages and enables the scheduled directory workflows. The project has **not** been deployed yet; these steps connect it to your GitHub and Supabase accounts.

## Before uploading

1. Extract `Doctor-Finder-Texas-V5-Audited.zip` to a normal folder, for example `C:\Projects\Doctor-Finder-V5`.
2. Open `assets/config.js` in Notepad or VS Code.
3. For now, leave the two Supabase values blank if you have not created your Supabase project. Do not put a secret key in this file. After creating Supabase, enter only the project URL and the `sb_publishable_...` key.
4. Check that the folder includes the hidden `.github\workflows` directory. It contains the deployment and scheduled import workflows. Do not omit it.

## Create the GitHub repository and push the files

1. Sign in at <https://github.com/new>.
2. Create a repository named `doctor-finder-texas`. A public repository is the simplest option on GitHub Free. GitHub Pages sites are public on the internet even when their source repository is private.
3. Do not initialize the repository with a README, license, or `.gitignore` because this project already has those files.
4. Install Git for Windows from <https://git-scm.com/download/win> if the `git` command is not available.
5. Open **PowerShell** and run the following commands, changing the folder path and GitHub username if needed:

```powershell
cd "C:\Projects\Doctor-Finder-V5"
git init
git add .
git commit -m "Add Doctor Finder Texas V5"
git branch -M main
git remote add origin https://github.com/YOUR-GITHUB-USERNAME/doctor-finder-texas.git
git push -u origin main
```

If Git asks you to identify yourself, set the name and email shown on your GitHub commits:

```powershell
git config --global user.name "Your Name"
git config --global user.email "YOUR-GITHUB-EMAIL"
```

The `.github` folder is important. Using Git commands ensures the workflow files are uploaded; a manual browser upload can accidentally omit hidden folders.

## Create and configure Supabase

1. Create a project at <https://supabase.com/>.
2. In the Supabase dashboard, open **SQL Editor** and run all of `database/migrations/001_initial_schema.sql`.
3. Under **Authentication → URL Configuration**, set the Site URL to:

   `https://YOUR-GITHUB-USERNAME.github.io/doctor-finder-texas/`

4. Add that same address to the allowed redirect URLs. Enable email confirmation if this is a public app and test the email round-trip.
5. In **Project Settings → API Keys**, copy the Project URL, the publishable key (`sb_publishable_...`), and the secret key (`sb_secret_...`).
6. Put only the URL and publishable key into `assets/config.js`:

```javascript
window.DOCTOR_FINDER_CONFIG = Object.freeze({
  supabaseUrl: 'https://YOUR-PROJECT-REF.supabase.co',
  supabasePublishableKey: 'sb_publishable_YOUR_KEY',
  directoryFeedPath: './data/texas-clinics.json'
});
```

7. Save the file and push the change:

```powershell
git add assets/config.js
git commit -m "Configure Doctor Finder Supabase client"
git push
```

## Add server-only GitHub Actions secrets

In your GitHub repository, open **Settings → Secrets and variables → Actions → New repository secret**. Add:

- `SUPABASE_URL` — your Supabase project URL.
- `SUPABASE_SECRET_KEY` — your `sb_secret_...` key. This must stay in GitHub Actions secrets and must never be committed to the repository or placed in browser files.

The old `SUPABASE_SERVICE_ROLE_KEY` is supported only as a temporary compatibility fallback for an existing legacy JWT key. A new setup should use `SUPABASE_SECRET_KEY`.

## Enable and run GitHub Pages

1. In the repository, open **Settings → Pages**.
2. Under **Build and deployment**, select **GitHub Actions** as the source.
3. Open the **Actions** tab. Wait for **Test and deploy Doctor Finder** to finish after your push. It runs browser tests, importer tests, release checks, builds the public website, and deploys it.
4. The site address will be `https://YOUR-GITHUB-USERNAME.github.io/doctor-finder-texas/`.
5. Open the address in a browser and test search, filters, clinic details, account registration/sign-in, saved clinics, and feedback. Confirm that email links return to this repository path.

## Load the Texas directory for the first time

The checked-in clinic JSON is intentionally empty. After the database migration and GitHub secrets are configured:

1. Open **Actions → Reconcile monthly Texas provider directory**.
2. Select **Run workflow** on the `main` branch.
3. Monitor the log and wait for the job to finish successfully. The CMS monthly archive is large; the initial import may encounter runner storage/time limits. A partial or failed import is not a completed directory.
4. Once the monthly import has completed, manually run **Refresh weekly Texas directory updates** once. Later, weekly refreshes are scheduled for Mondays and monthly reconciliations for the 16th.

The imported directory is stored in Supabase. The website reads it directly, so data refreshes do not require a new website deployment.

## Add verified insurance plan and appointment-link data

These records must be checked by a person against reliable sources. Use the CSV templates in `examples/`, save completed copies as `admin-data/insurance_networks.csv` and/or `admin-data/appointment_links.csv`, commit and push them, and run **Actions → Import reviewed insurance and appointment links**. Do not add member IDs, patient information, diagnoses, or appointment notes.

## If a workflow fails

1. Open the failed workflow under **Actions** and select the failed run.
2. Expand the red step to read the error. Do not assume a green deployment means the source data import succeeded; those are separate workflows.
3. Check that `SUPABASE_URL` and `SUPABASE_SECRET_KEY` are spelled correctly in repository secrets.
4. Confirm the SQL migration ran successfully in Supabase.
5. For the large initial import, check whether the runner ran out of disk space or time. Do not treat a partial import as complete; investigate and rerun only after correcting the cause.

## Important production limitations

- No public registry contains every Texas clinic. NPPES contains NPI records, not a complete census of physical clinics and not proof of licensure or current operation. Selected HHSC, HRSA, and DSHS sources broaden coverage but remain category-limited.
- Plan/network status is supported through manually reviewed evidence; there is no real-time member eligibility or benefits check.
- Appointment links point to external booking services; there are no live slots or in-app reservations.
- Feedback is product feedback for Doctor Finder, not public provider reviews.
- The app has no separate admin dashboard. Data imports and maintenance are managed through GitHub Actions and Supabase.
- Never put a `sb_secret_...` key, database password, SMTP credential, or any other private secret in Git, `assets/config.js`, or any file served to the browser.
