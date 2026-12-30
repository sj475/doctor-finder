-- Doctor Finder V5 database schema for Supabase / PostgreSQL.
-- Apply this migration in the Supabase SQL Editor before configuring the website.

create extension if not exists pgcrypto;

create table if not exists public.clinics (
  id text primary key,
  npi text,
  entity_type text,
  name text not null,
  category text not null default 'Healthcare provider',
  primary_taxonomy text,
  city text,
  state text not null default 'TX',
  postal_code text,
  address text,
  phone text,
  website text,
  source_url text,
  source_name text not null default 'Public directory record',
  status text not null default 'Public record — confirm current details',
  listing_status text not null default 'public_record',
  npi_status text not null default 'unknown',
  license_status text not null default 'not_checked',
  source_status text,
  updated_at timestamptz,
  last_seen_batch text,
  is_active boolean not null default true,
  created_at timestamptz not null default now(),
  modified_at timestamptz not null default now(),
  constraint clinics_state_length check (char_length(state) <= 30),
  constraint clinics_name_length check (char_length(name) between 1 and 180)
);

create index if not exists clinics_state_active_idx on public.clinics(state, is_active);
create index if not exists clinics_name_lower_idx on public.clinics(lower(name));
create index if not exists clinics_city_lower_idx on public.clinics(lower(city));
create index if not exists clinics_npi_idx on public.clinics(npi);
create index if not exists clinics_last_seen_batch_idx on public.clinics(source_name, last_seen_batch);

create table if not exists public.clinic_insurance_networks (
  id uuid primary key default gen_random_uuid(),
  clinic_id text not null references public.clinics(id) on delete cascade,
  payer_name text not null,
  plan_name text not null,
  network_status text not null check (network_status in ('in_network', 'out_of_network', 'unknown')),
  verified_at timestamptz not null,
  verification_source_url text not null,
  verification_method text not null default 'manual_source_review',
  is_active boolean not null default true,
  created_at timestamptz not null default now(),
  modified_at timestamptz not null default now(),
  unique (clinic_id, payer_name, plan_name)
);
create index if not exists clinic_insurance_lookup_idx on public.clinic_insurance_networks(clinic_id, payer_name, plan_name, verified_at desc);

create table if not exists public.clinic_appointment_links (
  id uuid primary key default gen_random_uuid(),
  clinic_id text not null references public.clinics(id) on delete cascade,
  booking_url text not null,
  source_url text not null,
  provider_name text not null default 'Practice website',
  verified_at timestamptz not null,
  is_active boolean not null default true,
  created_at timestamptz not null default now(),
  modified_at timestamptz not null default now(),
  unique (clinic_id, booking_url)
);
create index if not exists clinic_appointment_lookup_idx on public.clinic_appointment_links(clinic_id, verified_at desc);

create table if not exists public.saved_clinics (
  user_id uuid not null references auth.users(id) on delete cascade,
  clinic_id text not null references public.clinics(id) on delete cascade,
  created_at timestamptz not null default now(),
  primary key (user_id, clinic_id)
);
create index if not exists saved_clinics_user_idx on public.saved_clinics(user_id);

create table if not exists public.app_feedback (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  rating smallint not null check (rating between 1 and 5),
  comment text not null default '' check (char_length(comment) <= 800),
  page_path text not null default '/',
  created_at timestamptz not null default now()
);
create index if not exists app_feedback_user_idx on public.app_feedback(user_id, created_at desc);

create table if not exists public.directory_sync_runs (
  id uuid primary key default gen_random_uuid(),
  source_name text not null,
  batch_id text not null,
  status text not null check (status in ('started', 'succeeded', 'partial', 'failed')),
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  records_processed integer not null default 0,
  records_changed integer not null default 0,
  error_summary text,
  metadata jsonb not null default '{}'::jsonb
);
create index if not exists directory_sync_runs_finished_idx on public.directory_sync_runs(finished_at desc);

-- Rows not present in a complete source snapshot are marked for human review,
-- never deleted or described as closed solely because they disappeared.
create or replace function public.deactivate_nppes_providers(p_npis text[], p_batch_id text)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare changed_count integer;
begin
  update public.clinics
     set is_active = false,
         npi_status = 'deactivated',
         listing_status = 'npi_deactivated',
         status = 'NPI deactivated in the CMS monthly deactivation file',
         source_status = 'npi_deactivation_file',
         last_seen_batch = p_batch_id,
         modified_at = now()
   where source_name in ('CMS NPPES', 'CMS NPPES Secondary Practice Locations')
     and npi = any(coalesce(p_npis, '{}'::text[]));
  get diagnostics changed_count = row_count;
  return changed_count;
end;
$$;

create or replace function public.finalize_nppes_import(p_batch_id text)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare changed_count integer;
begin
  update public.clinics
     set listing_status = 'needs_review',
         status = 'Not present in latest complete NPPES file — confirm before relying on this listing',
         source_status = 'missing_from_latest_full_snapshot',
         modified_at = now()
   where source_name = 'CMS NPPES'
     and state = 'TX'
     and is_active = true
     and coalesce(last_seen_batch, '') <> p_batch_id
     and listing_status <> 'npi_deactivated';
  get diagnostics changed_count = row_count;
  return changed_count;
end;
$$;


create or replace function public.finalize_named_source_import(p_source_name text, p_batch_id text)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare changed_count integer;
begin
  update public.clinics
     set listing_status = 'needs_review',
         status = 'Not present in latest published source snapshot — confirm before relying on this listing',
         source_status = 'missing_from_latest_named_source_snapshot',
         modified_at = now()
   where source_name = p_source_name
     and state = 'TX'
     and is_active = true
     and coalesce(last_seen_batch, '') <> p_batch_id;
  get diagnostics changed_count = row_count;
  return changed_count;
end;
$$;

create or replace function public.finalize_hhsc_source_import(p_source_name text, p_batch_id text)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare changed_count integer;
begin
  update public.clinics
     set listing_status = 'needs_review',
         status = 'Not present in latest published HHSC directory — verify current license status',
         source_status = 'missing_from_latest_hhsc_snapshot',
         modified_at = now()
   where source_name = p_source_name
     and state = 'TX'
     and is_active = true
     and coalesce(last_seen_batch, '') <> p_batch_id;
  get diagnostics changed_count = row_count;
  return changed_count;
end;
$$;

alter table public.clinics enable row level security;
alter table public.clinic_insurance_networks enable row level security;
alter table public.clinic_appointment_links enable row level security;
alter table public.saved_clinics enable row level security;
alter table public.app_feedback enable row level security;
alter table public.directory_sync_runs enable row level security;

-- Anonymous and signed-in visitors may read public Texas directory listings.
drop policy if exists "Public can read current Texas clinics" on public.clinics;
create policy "Public can read current Texas clinics" on public.clinics
  for select to anon, authenticated using (state = 'TX' and is_active = true);

-- Only recent, source-backed plan/network records are visible publicly.
drop policy if exists "Public can read current insurance records" on public.clinic_insurance_networks;
create policy "Public can read current insurance records" on public.clinic_insurance_networks
  for select to anon, authenticated using (
    is_active = true
    and verified_at >= now() - interval '180 days'
    and verified_at <= now() + interval '1 day'
    and verification_source_url like 'https://%'
    and exists (
      select 1 from public.clinics c
      where c.id = clinic_insurance_networks.clinic_id
        and c.state = 'TX' and c.is_active = true
    )
  );

-- Only recent, source-backed external booking links are visible publicly.
drop policy if exists "Public can read current appointment links" on public.clinic_appointment_links;
create policy "Public can read current appointment links" on public.clinic_appointment_links
  for select to anon, authenticated using (
    is_active = true
    and verified_at >= now() - interval '180 days'
    and verified_at <= now() + interval '1 day'
    and booking_url like 'https://%'
    and source_url like 'https://%'
    and exists (
      select 1 from public.clinics c
      where c.id = clinic_appointment_links.clinic_id
        and c.state = 'TX' and c.is_active = true
    )
  );

-- A signed-in user can only access their own saved practices.
drop policy if exists "Users manage their own saved clinics" on public.saved_clinics;
create policy "Users manage their own saved clinics" on public.saved_clinics
  for all to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);

-- Feedback is private to its author; backend administrators can review it using server credentials.
drop policy if exists "Users submit their own feedback" on public.app_feedback;
create policy "Users submit their own feedback" on public.app_feedback
  for insert to authenticated with check (auth.uid() = user_id);
drop policy if exists "Users read their own feedback" on public.app_feedback;
create policy "Users read their own feedback" on public.app_feedback
  for select to authenticated using (auth.uid() = user_id);
drop policy if exists "Users delete their own feedback" on public.app_feedback;
create policy "Users delete their own feedback" on public.app_feedback
  for delete to authenticated using (auth.uid() = user_id);

drop policy if exists "Public can read successful directory syncs" on public.directory_sync_runs;
create policy "Public can read successful directory syncs" on public.directory_sync_runs
  for select to anon, authenticated using (status in ('succeeded', 'partial'));

-- No public insert/update/delete policies are defined for clinic or verification data.
-- The importer uses SUPABASE_SECRET_KEY (or the temporary legacy service-role secret) in GitHub Actions only.
grant select on public.clinics, public.clinic_insurance_networks, public.clinic_appointment_links, public.directory_sync_runs to anon, authenticated;
grant select, insert, delete on public.saved_clinics to authenticated;
grant select, insert, delete on public.app_feedback to authenticated;
-- PostgreSQL functions are executable by PUBLIC by default. Explicitly revoke this
-- before granting the importer role; otherwise a browser role could invoke stale-record reconciliation.
revoke all on function public.deactivate_nppes_providers(text[], text) from public, anon, authenticated;
revoke all on function public.finalize_nppes_import(text) from public, anon, authenticated;
revoke all on function public.finalize_hhsc_source_import(text, text) from public, anon, authenticated;
revoke all on function public.finalize_named_source_import(text, text) from public, anon, authenticated;
grant execute on function public.deactivate_nppes_providers(text[], text) to service_role;
grant execute on function public.finalize_nppes_import(text) to service_role;
grant execute on function public.finalize_hhsc_source_import(text, text) to service_role;
grant execute on function public.finalize_named_source_import(text, text) to service_role;

-- Server-side search keeps large statewide directories responsive on phones and
-- prevents downloading the entire NPPES-derived dataset to every visitor.
create extension if not exists pg_trgm;
create index if not exists clinics_name_trgm_idx on public.clinics using gin (name gin_trgm_ops);
create index if not exists clinics_address_trgm_idx on public.clinics using gin (address gin_trgm_ops);
create index if not exists clinics_city_trgm_idx on public.clinics using gin (city gin_trgm_ops);
create index if not exists clinics_category_trgm_idx on public.clinics using gin (category gin_trgm_ops);
create index if not exists clinics_npi_idx on public.clinics(npi);
create index if not exists clinics_category_lower_idx on public.clinics(lower(category));
create index if not exists clinics_city_lower_idx on public.clinics(lower(city));

create or replace function public.texas_directory_facets()
returns jsonb
language sql
stable
security invoker
set search_path = public, pg_temp
as $$
  select jsonb_build_object(
    'categories', coalesce((
      select jsonb_agg(category order by category)
      from (select distinct category from public.clinics where state = 'TX' and is_active = true and nullif(category, '') is not null) c
    ), '[]'::jsonb),
    'cities', coalesce((
      select jsonb_agg(city order by city)
      from (select distinct city from public.clinics where state = 'TX' and is_active = true and nullif(city, '') is not null) c
    ), '[]'::jsonb),
    'payers', coalesce((
      select jsonb_agg(payer_name order by payer_name)
      from (
        select distinct n.payer_name
        from public.clinic_insurance_networks n
        join public.clinics c on c.id = n.clinic_id
        where c.state = 'TX' and c.is_active = true
          and n.is_active = true
          and n.verified_at >= now() - interval '180 days'
          and n.verified_at <= now() + interval '1 day'
          and n.verification_source_url like 'https://%'
          and nullif(trim(n.payer_name), '') is not null
      ) p
    ), '[]'::jsonb)
  );
$$;

create or replace function public.search_texas_clinics(
  p_query text default null,
  p_city text default null,
  p_category text default null,
  p_payer text default null,
  p_plan text default null,
  p_network_only boolean default false,
  p_saved_only boolean default false,
  p_saved_ids text[] default '{}'::text[],
  p_sort text default 'name-asc',
  p_offset integer default 0,
  p_limit integer default 24
)
returns jsonb
language sql
stable
security invoker
set search_path = public, pg_temp
as $$
  with filtered as materialized (
    select c.*
    from public.clinics c
    where c.state = 'TX'
      and c.is_active = true
      and (nullif(trim(p_query), '') is null or
           c.name ilike '%' || trim(p_query) || '%' or
           c.category ilike '%' || trim(p_query) || '%' or
           c.city ilike '%' || trim(p_query) || '%' or
           c.address ilike '%' || trim(p_query) || '%' or
           c.npi like trim(p_query) || '%' or
           c.postal_code like trim(p_query) || '%')
      and (nullif(trim(p_city), '') is null or lower(c.city) = lower(trim(p_city)))
      and (nullif(trim(p_category), '') is null or lower(c.category) = lower(trim(p_category)))
      and (not coalesce(p_saved_only, false) or c.id = any(coalesce(p_saved_ids, '{}'::text[])))
      and (not coalesce(p_network_only, false) or exists (
        select 1
        from public.clinic_insurance_networks n
        where n.clinic_id = c.id
          and n.is_active = true
          and n.network_status = 'in_network'
          and n.verified_at >= now() - interval '180 days'
          and n.verified_at <= now() + interval '1 day'
          and n.verification_source_url like 'https://%'
          and (nullif(trim(p_payer), '') is null or lower(n.payer_name) = lower(trim(p_payer)))
          and (nullif(trim(p_plan), '') is null or lower(n.plan_name) = lower(trim(p_plan)))
      ))
  ), paged as (
    select * from filtered
    order by name asc, id asc
    limit least(greatest(coalesce(p_limit, 24), 1), 100)
    offset greatest(coalesce(p_offset, 0), 0)
  )
  select jsonb_build_object(
    'rows', coalesce((select jsonb_agg(to_jsonb(p)) from paged p), '[]'::jsonb),
    'total_count', (select count(*) from filtered)
  );
$$;

revoke all on function public.texas_directory_facets() from PUBLIC, anon, authenticated;
revoke all on function public.search_texas_clinics(text, text, text, text, text, boolean, boolean, text[], text, integer, integer) from PUBLIC, anon, authenticated;
grant execute on function public.texas_directory_facets() to anon, authenticated;
grant execute on function public.search_texas_clinics(text, text, text, text, text, boolean, boolean, text[], text, integer, integer) to anon, authenticated;


create or replace function public.clinic_directory_enrichment(p_clinic_ids text[] default '{}'::text[])
returns jsonb
language sql
stable
security invoker
set search_path = public, pg_temp
as $$
  select jsonb_build_object(
    'networks', coalesce((
      select jsonb_agg(to_jsonb(n))
      from public.clinic_insurance_networks n
      where n.clinic_id = any(coalesce(p_clinic_ids, '{}'::text[]))
        and n.is_active = true
        and n.verified_at >= now() - interval '180 days'
        and n.verified_at <= now() + interval '1 day'
        and n.verification_source_url like 'https://%'
    ), '[]'::jsonb),
    'appointments', coalesce((
      select jsonb_agg(to_jsonb(a))
      from public.clinic_appointment_links a
      where a.clinic_id = any(coalesce(p_clinic_ids, '{}'::text[]))
        and a.is_active = true
        and a.verified_at >= now() - interval '180 days'
        and a.verified_at <= now() + interval '1 day'
        and a.booking_url like 'https://%'
        and a.source_url like 'https://%'
    ), '[]'::jsonb)
  );
$$;

revoke all on function public.clinic_directory_enrichment(text[]) from PUBLIC, anon, authenticated;
grant execute on function public.clinic_directory_enrichment(text[]) to anon, authenticated;
