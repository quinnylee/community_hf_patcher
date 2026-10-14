import sqlite3
import csv
import os
import sys
from pathlib import Path

# When doing an evaluation of the restart files created by NRDS, I compared the outputs to the USGS
# gage output for those associated catchments. These gages had a suspicious amount of error, where
# the observed value was many times greater than the value at the catchment in the restart file.
# This is why I am suspicious that these gages are tied to the wrong flowpath.

SUSPICIOUS_GAGES = [
    "gages-01014000",
    "gages-02032515",
    "gages-02138520",
    "gages-021556525",
    "gages-02172002",
    "gages-02233500",
    "gages-023432415",
    "gages-02344396",
    "gages-02420000",
    "gages-03042000",
    "gages-03612600",
    "gages-06486000",
    "gages-06796000",
    "gages-06807000",
    "gages-06813500",
    "gages-06818000",
    "gages-06910450",
    "gages-06934500",
    "gages-07020500",
    "gages-07022000",
    "gages-07179500",
    "gages-07289000",
    "gages-07381490",
    "gages-09234500",
    "gages-09261000",
    "gages-09272400",
    "gages-09402500",
    "gages-09404200",
    "gages-09406100",
    "gages-094196784",
    "gages-09419753",
    "gages-09429500",
    "gages-11055500",
    "gages-11073495",
    "gages-11509500",
    "gages-11516530",
    "gages-12399500",
    "gages-13154500",
    "gages-13172500",
    "gages-13334300",
]


def get_nexus_from_gage(gage_ids: list[str], sqlite_db_path: str) -> tuple[dict, list]:
    """Given a list of USGS gage IDs, get the list of corresponding nexus IDs. According to Josh,
    we are pretty confident that the nexus mapping is correct.

    Args:
        gage_ids (list[str]): List of USGS gage IDs, in the format "gages-00000000"
        sqlite_db_path (str): Path to hydrofabric geopackage

    Returns:
        tuple[dict, list]: Dictionary of {gage: nex-id} and list of nexus IDs
    """
    # Connect to the SQLite database
    try:
        conn = sqlite3.connect(sqlite_db_path)
        cursor = conn.cursor()

        gage_placeholders = ", ".join(["?"] * len(gage_ids))
        # Query to get the database areas for each gage along with toid
        query = f"""
        SELECT nex_id, id, hl_uri
        FROM 'hydrolocations'
        WHERE hl_uri IN ({gage_placeholders})
        """
        cursor.execute(query, gage_ids)

        db_info = {}
        nexuses = []
        for row in cursor.fetchall():
            nexus, wb_id, gage = row
            nexuses.append(nexus)
            try:
                db_info[gage] = {"nexus": nexus, "wb_id": wb_id}
            except (ValueError, TypeError) as e:
                print(f"Warning: Could not process database row for gage {gage}: {e}")

        print(f"Retrieved {len(db_info)} gages from database.")
        conn.close()
        return db_info, nexuses

    except Exception as e:
        print(f"Error accessing SQLite database: {e}")
        if "conn" in locals():
            conn.close()
        raise


def get_wbids_from_nexus(nexuses: list, sqlite_db_path: str) -> dict:
    """Given a list of nexuses, find all the associated WB_ids and total drainage areas.

    Args:
        nexuses (list): List of nexus IDs
        sqlite_db_path (str): Path to hydrofabric geopackage

    Returns:
        dict: {nex-id: {wb-id-1: area-1, wb-id-2: area-2, ...}, ...}
    """
    try:
        # Find other potential wbs for those nexuses
        nexus_placeholders = ", ".join(["?"] * len(nexuses))
        query = f"""
        SELECT id, toid, tot_drainage_areasqkm
        FROM 'flowpaths'
        WHERE toid in ({nexus_placeholders})
        """
        conn = sqlite3.connect(sqlite_db_path)
        cursor = conn.cursor()
        cursor.execute(query, nexuses)
        area_info = {}
        for row in cursor.fetchall():
            wb_id, toid, tot_drainage_areasqkm = row
            try:
                if toid not in area_info:
                    area_info[toid] = {wb_id: tot_drainage_areasqkm}
                else:
                    area_info[toid][wb_id] = tot_drainage_areasqkm
            except (ValueError, TypeError) as e:
                print(f"Warning: Could not process database row for nexus ID {toid}: {e}")
        conn.close()
        return area_info
    except Exception as e:
        print(f"Error accessing SQLite database: {e}")
        if "conn" in locals():
            conn.close()
        raise

def get_corrected_wbid_from_gage(gage_ids: list[str], sqlite_db_path: str) -> list[list[str]]:
    """For each gage, find the correct WB ID.

    Args:
        gage_ids (list[str]): List of USGS gage IDs
        sqlite_db_path (str): Path to the SQLite database
    Returns:
        list[list[str]]: List of corrections (gage and WB_ID)
    """

    db_info, nexuses = get_nexus_from_gage(gage_ids, sqlite_db_path)

    area_info = get_wbids_from_nexus(nexuses, sqlite_db_path)
    corrections = []
    for gage in list(db_info.keys()):
        nexus = db_info[gage]["nexus"]
        original_wb = db_info[gage]["wb_id"]

        original_area = area_info[nexus][original_wb]
        all_areas = list(area_info[nexus].values())

        max_area = max(all_areas)
        if original_area == max_area:
            continue
        # This is pretty crude (to automatically assign the value with the largest drainage area),
        # but it works ok
        # We could cross reference with the gage_area.csv, but there seem to be errors in the source
        # material as well
        corrected_wb_id = next(
            (
                key
                for key, value in area_info[nexus].items()
                if value == max_area
            )
        )

        corrections.append([gage,corrected_wb_id])

    print(f"Initial discrepancies found: {len(corrections)}")

    return corrections

def write_to_file(corrections: list[list[str]]) -> None:
    """Writes gage-WB corrections to a CSV

    Args:
        corrections (list[list[str]]): [[gage-1, correct-wb-1], [gage-2, correct-wb-2], ...]
    """
    # Write replacements to a CSV file
    replacements_file = "gage_replacements.csv"
    with open(replacements_file, "w", newline="", encoding="utf-8") as csvfile:
        fieldnames = [
            "gage_id",
            "replacement_fp_id",
        ]
        writer = csv.writer(csvfile)

        writer.writerow(fieldnames)
        for repl in corrections:
            writer.writerow(repl)

    print(f"Potential replacements written to {replacements_file}")


if __name__ == "__main__":

    sqlite_db = sys.argv[1]

    if not os.path.exists(sqlite_db):
        print(f"Error: SQLite database '{sqlite_db}' not found.")
        sys.exit(1)

    replacements = get_corrected_wbid_from_gage(SUSPICIOUS_GAGES, sqlite_db)
    write_to_file(replacements)
