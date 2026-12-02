
/*!40101 SET @OLD_CHARACTER_SET_CLIENT=@@CHARACTER_SET_CLIENT */;
/*!40101 SET @OLD_CHARACTER_SET_RESULTS=@@CHARACTER_SET_RESULTS */;
/*!40101 SET @OLD_COLLATION_CONNECTION=@@COLLATION_CONNECTION */;
/*!40101 SET NAMES utf8mb4 */;
/*!40103 SET @OLD_TIME_ZONE=@@TIME_ZONE */;
/*!40103 SET TIME_ZONE='+00:00' */;
/*!40014 SET @OLD_UNIQUE_CHECKS=@@UNIQUE_CHECKS, UNIQUE_CHECKS=0 */;
/*!40014 SET @OLD_FOREIGN_KEY_CHECKS=@@FOREIGN_KEY_CHECKS, FOREIGN_KEY_CHECKS=0 */;
/*!40101 SET @OLD_SQL_MODE=@@SQL_MODE, SQL_MODE='NO_AUTO_VALUE_ON_ZERO' */;
/*M!100616 SET @OLD_NOTE_VERBOSITY=@@NOTE_VERBOSITY, NOTE_VERBOSITY=0 */;

CREATE DATABASE /*!32312 IF NOT EXISTS*/ `alts_wealth_watch` /*!40100 DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci */;

USE `alts_wealth_watch`;
DROP TABLE IF EXISTS `AssetMatchCache`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `AssetMatchCache` (
  `cache_id` int(11) NOT NULL AUTO_INCREMENT,
  `kind` varchar(20) NOT NULL,
  `lookup_key` varchar(200) NOT NULL,
  `matched_ids` text DEFAULT NULL,
  `confidence` decimal(4,2) DEFAULT NULL,
  `reason` varchar(255) DEFAULT NULL,
  `date_created` datetime NOT NULL,
  PRIMARY KEY (`cache_id`),
  UNIQUE KEY `lookup_key` (`lookup_key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `Assets`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `Assets` (
  `asset_id` int(11) NOT NULL AUTO_INCREMENT,
  `declaration_id` int(11) NOT NULL,
  `asset_type` enum('land','vehicle','shares','other') NOT NULL,
  `description` text NOT NULL,
  `self_declared_value` decimal(14,2) DEFAULT NULL,
  `county` varchar(50) DEFAULT NULL,
  `size_value` decimal(12,2) DEFAULT NULL,
  `size_unit` varchar(10) DEFAULT NULL,
  `land_use` varchar(20) DEFAULT NULL,
  `title_number` varchar(100) DEFAULT NULL,
  `make` varchar(50) DEFAULT NULL,
  `model` varchar(50) DEFAULT NULL,
  `year_of_manufacture` int(11) DEFAULT NULL,
  `registration_number` varchar(20) DEFAULT NULL,
  `company` varchar(100) DEFAULT NULL,
  `quantity` bigint(20) DEFAULT NULL,
  PRIMARY KEY (`asset_id`),
  KEY `declaration_id` (`declaration_id`),
  CONSTRAINT `Assets_ibfk_1` FOREIGN KEY (`declaration_id`) REFERENCES `Declarations` (`declaration_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `DeclarationVersions`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `DeclarationVersions` (
  `version_id` int(11) NOT NULL AUTO_INCREMENT,
  `declaration_id` int(11) NOT NULL,
  `version_number` int(11) NOT NULL,
  `date_created` datetime DEFAULT NULL,
  `change_notes` text DEFAULT NULL,
  `snapshot` text DEFAULT NULL,
  PRIMARY KEY (`version_id`),
  KEY `declaration_id` (`declaration_id`),
  CONSTRAINT `DeclarationVersions_ibfk_1` FOREIGN KEY (`declaration_id`) REFERENCES `Declarations` (`declaration_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `Declarations`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `Declarations` (
  `declaration_id` int(11) NOT NULL AUTO_INCREMENT,
  `user_id` int(11) NOT NULL,
  `filing_period` varchar(20) NOT NULL,
  `annual_income` decimal(12,2) DEFAULT NULL,
  `status` enum('draft','submitted','returned','accepted','under_verification','verified','discrepancy') NOT NULL,
  `date_submitted` datetime DEFAULT NULL,
  `current_version_no` int(11) DEFAULT 1,
  `confirmation_checked` tinyint(1) DEFAULT NULL,
  PRIMARY KEY (`declaration_id`),
  KEY `user_id` (`user_id`),
  CONSTRAINT `Declarations_ibfk_1` FOREIGN KEY (`user_id`) REFERENCES `Users` (`user_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `Evidence`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `Evidence` (
  `evidence_id` int(11) NOT NULL AUTO_INCREMENT,
  `asset_id` int(11) NOT NULL,
  `original_name` varchar(255) NOT NULL,
  `stored_name` varchar(100) NOT NULL,
  `mime_type` varchar(100) NOT NULL,
  `file_size` int(11) NOT NULL,
  `checksum` varchar(64) NOT NULL,
  `uploaded_by` int(11) NOT NULL,
  `date_uploaded` datetime NOT NULL,
  `removed_at` datetime DEFAULT NULL,
  `removed_by` int(11) DEFAULT NULL,
  PRIMARY KEY (`evidence_id`),
  UNIQUE KEY `stored_name` (`stored_name`),
  KEY `asset_id` (`asset_id`),
  KEY `uploaded_by` (`uploaded_by`),
  CONSTRAINT `Evidence_ibfk_1` FOREIGN KEY (`asset_id`) REFERENCES `Assets` (`asset_id`),
  CONSTRAINT `Evidence_ibfk_2` FOREIGN KEY (`uploaded_by`) REFERENCES `Users` (`user_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `LandBenchmarks`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `LandBenchmarks` (
  `benchmark_id` int(11) NOT NULL AUTO_INCREMENT,
  `county` varchar(50) DEFAULT NULL,
  `land_use` varchar(20) DEFAULT NULL,
  `unit` varchar(30) NOT NULL,
  `low_value` decimal(14,2) NOT NULL,
  `high_value` decimal(14,2) NOT NULL,
  `source` varchar(255) NOT NULL,
  `effective_date` date NOT NULL,
  `notes` text DEFAULT NULL,
  `status` varchar(20) NOT NULL,
  `created_by` int(11) NOT NULL,
  `date_created` datetime NOT NULL,
  `retired_at` datetime DEFAULT NULL,
  `replaced_by` int(11) DEFAULT NULL,
  PRIMARY KEY (`benchmark_id`),
  KEY `created_by` (`created_by`),
  KEY `replaced_by` (`replaced_by`),
  CONSTRAINT `LandBenchmarks_ibfk_1` FOREIGN KEY (`created_by`) REFERENCES `Users` (`user_id`),
  CONSTRAINT `LandBenchmarks_ibfk_2` FOREIGN KEY (`replaced_by`) REFERENCES `LandBenchmarks` (`benchmark_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `Liabilities`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `Liabilities` (
  `liability_id` int(11) NOT NULL AUTO_INCREMENT,
  `declaration_id` int(11) NOT NULL,
  `liability_type` enum('loan','mortgage','other') NOT NULL,
  `description` text NOT NULL,
  `amount` decimal(14,2) DEFAULT NULL,
  PRIMARY KEY (`liability_id`),
  KEY `declaration_id` (`declaration_id`),
  CONSTRAINT `Liabilities_ibfk_1` FOREIGN KEY (`declaration_id`) REFERENCES `Declarations` (`declaration_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `ReviewLog`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `ReviewLog` (
  `log_id` int(11) NOT NULL AUTO_INCREMENT,
  `declaration_id` int(11) NOT NULL,
  `admin_id` int(11) NOT NULL,
  `action` enum('accept','return','refer','verify_consistent','verify_discrepancy') NOT NULL,
  `comment` text DEFAULT NULL,
  `date_actioned` datetime DEFAULT NULL,
  PRIMARY KEY (`log_id`),
  KEY `declaration_id` (`declaration_id`),
  KEY `admin_id` (`admin_id`),
  CONSTRAINT `ReviewLog_ibfk_1` FOREIGN KEY (`declaration_id`) REFERENCES `Declarations` (`declaration_id`),
  CONSTRAINT `ReviewLog_ibfk_2` FOREIGN KEY (`admin_id`) REFERENCES `Users` (`user_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `SharesBenchmarks`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `SharesBenchmarks` (
  `benchmark_id` int(11) NOT NULL AUTO_INCREMENT,
  `company` varchar(100) NOT NULL,
  `unit` varchar(30) NOT NULL,
  `low_value` decimal(14,2) NOT NULL,
  `high_value` decimal(14,2) NOT NULL,
  `source` varchar(255) NOT NULL,
  `effective_date` date NOT NULL,
  `notes` text DEFAULT NULL,
  `status` varchar(20) NOT NULL,
  `created_by` int(11) NOT NULL,
  `date_created` datetime NOT NULL,
  `retired_at` datetime DEFAULT NULL,
  `replaced_by` int(11) DEFAULT NULL,
  `code` varchar(20) DEFAULT NULL,
  PRIMARY KEY (`benchmark_id`),
  KEY `created_by` (`created_by`),
  KEY `replaced_by` (`replaced_by`),
  CONSTRAINT `SharesBenchmarks_ibfk_1` FOREIGN KEY (`created_by`) REFERENCES `Users` (`user_id`),
  CONSTRAINT `SharesBenchmarks_ibfk_2` FOREIGN KEY (`replaced_by`) REFERENCES `SharesBenchmarks` (`benchmark_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `Users`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `Users` (
  `user_id` int(11) NOT NULL AUTO_INCREMENT,
  `full_name` varchar(150) NOT NULL,
  `email` varchar(100) NOT NULL,
  `password_hash` varchar(255) DEFAULT NULL,
  `reset_token` varchar(64) DEFAULT NULL,
  `reset_token_expiry` datetime DEFAULT NULL,
  `role` enum('official','admin') NOT NULL,
  `department` varchar(100) DEFAULT NULL,
  `position_title` varchar(100) DEFAULT NULL,
  `county` varchar(50) DEFAULT NULL,
  `date_of_birth` date DEFAULT NULL,
  `marital_status` varchar(30) DEFAULT NULL,
  `physical_address` varchar(200) DEFAULT NULL,
  `account_status` enum('invited','active','disabled') NOT NULL,
  `mfa_secret` varchar(64) DEFAULT NULL,
  `mfa_enabled` tinyint(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (`user_id`),
  UNIQUE KEY `email` (`email`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `Valuations`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `Valuations` (
  `valuation_id` int(11) NOT NULL AUTO_INCREMENT,
  `asset_id` int(11) NOT NULL,
  `benchmark_value` decimal(14,2) DEFAULT NULL,
  `gap_percentage` decimal(7,2) DEFAULT NULL,
  `flag_tier` enum('pass','moderate','high_priority') NOT NULL,
  `status` enum('active','superseded') NOT NULL DEFAULT 'active',
  `declaration_version` int(11) DEFAULT NULL,
  `input_hash` varchar(64) DEFAULT NULL,
  `date_generated` datetime DEFAULT NULL,
  `benchmark_low` decimal(14,2) DEFAULT NULL,
  `benchmark_high` decimal(14,2) DEFAULT NULL,
  `benchmark_source` varchar(255) DEFAULT NULL,
  `benchmark_effective_date` date DEFAULT NULL,
  `benchmark_reference` varchar(100) DEFAULT NULL,
  `match_method` varchar(20) DEFAULT NULL,
  `match_reason` varchar(255) DEFAULT NULL,
  `justification` text DEFAULT NULL,
  PRIMARY KEY (`valuation_id`),
  KEY `asset_lookup` (`asset_id`),
  CONSTRAINT `Valuations_ibfk_1` FOREIGN KEY (`asset_id`) REFERENCES `Assets` (`asset_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `VehicleBenchmarks`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `VehicleBenchmarks` (
  `benchmark_id` int(11) NOT NULL AUTO_INCREMENT,
  `make` varchar(50) NOT NULL,
  `model` varchar(50) NOT NULL,
  `body_type` varchar(50) DEFAULT NULL,
  `unit` varchar(30) NOT NULL,
  `low_value` decimal(14,2) NOT NULL,
  `high_value` decimal(14,2) NOT NULL,
  `source` varchar(255) NOT NULL,
  `effective_date` date NOT NULL,
  `notes` text DEFAULT NULL,
  `status` varchar(20) NOT NULL,
  `created_by` int(11) NOT NULL,
  `date_created` datetime NOT NULL,
  `retired_at` datetime DEFAULT NULL,
  `replaced_by` int(11) DEFAULT NULL,
  PRIMARY KEY (`benchmark_id`),
  KEY `created_by` (`created_by`),
  KEY `replaced_by` (`replaced_by`),
  CONSTRAINT `VehicleBenchmarks_ibfk_1` FOREIGN KEY (`created_by`) REFERENCES `Users` (`user_id`),
  CONSTRAINT `VehicleBenchmarks_ibfk_2` FOREIGN KEY (`replaced_by`) REFERENCES `VehicleBenchmarks` (`benchmark_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
DROP TABLE IF EXISTS `VehicleMatchCache`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!40101 SET character_set_client = utf8mb4 */;
CREATE TABLE `VehicleMatchCache` (
  `cache_id` int(11) NOT NULL AUTO_INCREMENT,
  `lookup_key` varchar(160) NOT NULL,
  `make` varchar(50) DEFAULT NULL,
  `model` varchar(50) DEFAULT NULL,
  `year_of_manufacture` int(11) DEFAULT NULL,
  `matched_ids` text DEFAULT NULL,
  `confidence` decimal(4,2) DEFAULT NULL,
  `reason` varchar(255) DEFAULT NULL,
  `date_created` datetime NOT NULL,
  PRIMARY KEY (`cache_id`),
  UNIQUE KEY `lookup_key` (`lookup_key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40103 SET TIME_ZONE=@OLD_TIME_ZONE */;

/*!40101 SET SQL_MODE=@OLD_SQL_MODE */;
/*!40014 SET FOREIGN_KEY_CHECKS=@OLD_FOREIGN_KEY_CHECKS */;
/*!40014 SET UNIQUE_CHECKS=@OLD_UNIQUE_CHECKS */;
/*!40101 SET CHARACTER_SET_CLIENT=@OLD_CHARACTER_SET_CLIENT */;
/*!40101 SET CHARACTER_SET_RESULTS=@OLD_CHARACTER_SET_RESULTS */;
/*!40101 SET COLLATION_CONNECTION=@OLD_COLLATION_CONNECTION */;
/*M!100616 SET NOTE_VERBOSITY=@OLD_NOTE_VERBOSITY */;

