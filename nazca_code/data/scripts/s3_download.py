import boto3
from pathlib import Path

BUCKET = "nazcadropbox"
# walks up two folders from the script to data/, then into source/.
SOURCE = Path(__file__).parent.parent / "source"

# set of filenames we'll check against before downloading anything.
SKIP = {".DS_Store", ".gitkeep", "Thumbs.db"}

# lists all the files in the bucket
def list_all_files(s3):
    # boto3 uses a "paginator" because S3 buckets 
    # can have thousands of files — it fetches them in chunks:
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=BUCKET):
        for obj in page.get("Contents", []):
            # yield means it hands you one file key at a time instead 
            # of loading the whole list into memory. 
            # A "key" in S3 is just the full path of a file
            yield obj["Key"]

def download_file(s3, key):
    # gets the filename from the full path
    filename = Path(key).name
    # bail early if it's a junk file
    if filename in SKIP:
        return
    
    # builds the full local path, keeping same folder strucutre as in s3
    local_path = SOURCE / key
    # skip if already downloaded
    if local_path.exists():
        print(f"  skip (exists): {key}")
        return
    
    # create any missing folders automatically
    local_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"  downloading: {key}")
    # actual download
    s3.download_file(BUCKET, key, str(local_path))

def main():
    # connects to AWS using the credentials setup with the 
    # aws configure command I put in the terminal already
    s3 = boto3.client("s3")
    print(f"Connecting to bucket: {BUCKET}")
    print(f"Saving to: {SOURCE}\n")

    downloaded = 0
    skipped = 0
    # go through every file key in the s3 bucket
    for key in list_all_files(s3):
        before = SOURCE / key
        download_file(s3, key)
        if (SOURCE / key).exists():
            downloaded += 1
        else:
            skipped += 1

    print(f"\nDone. {downloaded} files downloaded, {skipped} skipped.")

if __name__ == "__main__":
    main()


