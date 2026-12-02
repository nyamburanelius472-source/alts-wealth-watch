-- ALTS Wealth Watch - reviewer decision rename and resubmission support
--
-- Verified before writing: Declarations.status is
--   enum('draft','submitted','approved','rejected','escalated')
-- and ReviewLog.action is
--   enum('approve','reject','escalate')
--
-- Order matters: add the new enum values, migrate the rows that use the old
-- ones, then remove the old values.

USE `alts_wealth_watch`;

-- 1. Widen the status enum so both old and new values are legal.

ALTER TABLE `Declarations`
  MODIFY `status` enum('draft','submitted','approved','rejected','escalated','returned','accepted','under_verification') NOT NULL;

-- 2. Widen the action enum the same way.

ALTER TABLE `ReviewLog`
  MODIFY `action` enum('approve','reject','escalate','accept','return','refer') NOT NULL;

-- 3. Keep a full copy of the filing with every version.

ALTER TABLE `DeclarationVersions`
  ADD COLUMN `snapshot` text DEFAULT NULL AFTER `change_notes`;

-- 4. Migrate existing rows to the new names.

UPDATE `Declarations` SET `status` = 'accepted'           WHERE `status` = 'approved';
UPDATE `Declarations` SET `status` = 'returned'           WHERE `status` = 'rejected';
UPDATE `Declarations` SET `status` = 'under_verification' WHERE `status` = 'escalated';

UPDATE `ReviewLog` SET `action` = 'accept' WHERE `action` = 'approve';
UPDATE `ReviewLog` SET `action` = 'return' WHERE `action` = 'reject';
UPDATE `ReviewLog` SET `action` = 'refer'  WHERE `action` = 'escalate';

-- 5. Drop the old values now that nothing uses them.

ALTER TABLE `Declarations`
  MODIFY `status` enum('draft','submitted','returned','accepted','under_verification') NOT NULL;

ALTER TABLE `ReviewLog`
  MODIFY `action` enum('accept','return','refer') NOT NULL;

-- =====================================================================
-- Round 2: valuations follow resubmission, evidence soft delete
--
-- Valuations was UNIQUE KEY `asset_id`, which allowed only one valuation
-- per asset. Superseded rows need to survive beside the active one, so the
-- unique key becomes a plain index. The foreign key needs an index of its
-- own first, otherwise the unique key cannot be dropped.
-- =====================================================================

ALTER TABLE `Valuations`
  ADD INDEX `asset_lookup` (`asset_id`);

ALTER TABLE `Valuations`
  DROP INDEX `asset_id`;

ALTER TABLE `Valuations`
  ADD COLUMN `status` enum('active','superseded') NOT NULL DEFAULT 'active' AFTER `flag_tier`,
  ADD COLUMN `declaration_version` int(11) DEFAULT NULL AFTER `status`,
  ADD COLUMN `input_hash` varchar(64) DEFAULT NULL AFTER `declaration_version`;

UPDATE `Valuations` SET `status` = 'active' WHERE `status` <> 'active';

ALTER TABLE `Evidence`
  ADD COLUMN `removed_at` datetime DEFAULT NULL AFTER `date_uploaded`,
  ADD COLUMN `removed_by` int(11) DEFAULT NULL AFTER `removed_at`;

-- =====================================================================
-- Round 3: symmetric gap percentage
--
-- gap_percentage is now (declared - reference) / reference * 100, so a
-- negative value means the declared amount is below the price list and a
-- positive value means it is above. No schema change is needed: the
-- column already holds a signed decimal.
--
-- This statement supersedes the active valuations whose gap was computed
-- with the old formula. Their replacements were created by the backfill
-- script, which copies the benchmark figures unchanged and recomputes
-- gap_percentage, flag_tier and the justification text.
-- =====================================================================

UPDATE `Valuations` SET `status` = 'superseded' WHERE `status` = 'active';

-- =====================================================================
-- Round 4: verification outcomes
--
-- Two new declaration statuses and two new review actions. This only
-- widens the enums; no existing row is rewritten and no old value is
-- removed.
-- =====================================================================

ALTER TABLE `Declarations`
  MODIFY `status` enum('draft','submitted','returned','accepted','under_verification','verified','discrepancy') NOT NULL;

ALTER TABLE `ReviewLog`
  MODIFY `action` enum('accept','return','refer','verify_consistent','verify_discrepancy') NOT NULL;
