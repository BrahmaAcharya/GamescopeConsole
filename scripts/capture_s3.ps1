<#
THE CAPTURE BUCKET (capture-1e, 2026-12-10): the phones upload straight into our S3, on links the app team's API
server signs with a role of ours. The design: D:\Gamescope\API\CAPTURE_API_PIPELINE_ADDENDUM.md sections 2.2, 3.1, 3.2.

  -Action setup         the bucket (SSE-S3, no public access, TLS only, unfinished uploads aborted after 14 days),
                        the event queue (S3 -> SQS on capture/ for manifest.json and session.json; capture-test/ is
                        never evented), and the signer role trusting the app team's server role (-ServerRoleArn).
                        If that role is in our account, its own role gets the permissions instead and no signer role
                        is made. Safe to run again: what exists is checked and re-set, the external id is kept.
  -Action show          what is there now: bucket settings, queue, events, the signer role and its external id.
  -Action check-link    one signed link the app team's server made (-Url): the regional address, no SDK checksum
                        parameters, Content-MD5 signed, at most 30 minutes.
  -Action check-upload  one recording's folder (-Prefix capture-test/<club>/<session>/<camera>/<runId>/): its
                        manifest.json against the objects (sizes; -Sha also downloads each file and checks SHA-256).
  -Action list-test     everything under capture-test/.

  -DryRun prints what setup would do and changes nothing.
Run it from a PowerShell window with the gamescope profile: the assistant never runs it.
#>
param(
    [ValidateSet("setup", "show", "check-link", "check-upload", "list-test")]
    [string]$Action = "show",
    [string]$ServerRoleArn = "",
    [string]$Url = "",
    [string]$Prefix = "",
    [switch]$Sha,
    [string]$Region = "us-east-1",
    [string]$AwsProfile = "gamescope",
    [switch]$DryRun
)
$ErrorActionPreference = "Stop"
$env:AWS_PROFILE = $AwsProfile
$env:AWS_REGION = $Region
$env:AWS_DEFAULT_REGION = $Region
$tmp = Join-Path $env:TEMP "gamescope_capture"
New-Item -ItemType Directory -Force $tmp | Out-Null

$SIGNER = "gamescope-capture-signer"
$SIGN_POLICY = "gamescope-capture-sign"
$QUEUE = "gamescope-capture-events"
$ABORT_DAYS = 14
$LINK_MAX_S = 1800

function Say($m) { Write-Host $m }
function Plan($m) { if ($DryRun) { Write-Host "  (dry) $m"; return $true }; Write-Host "  $m"; return $false }
function JsonFile($name, $obj) {
    # UTF-8 WITHOUT a BOM (the CLI rejects a BOM'd JSON file) -> "file://<path>"
    $p = Join-Path $tmp $name
    [System.IO.File]::WriteAllText($p, ($obj | ConvertTo-Json -Depth 12))
    return "file://$p"
}
function Invoke-AwsCli {
    # a native aws call that stops the script when it fails (PowerShell 5.1 does not stop on an exit code)
    $out = & aws @args
    if ($LASTEXITCODE -ne 0) { throw "aws $($args -join ' ') failed (exit $LASTEXITCODE)" }
    return $out
}

$acct = Invoke-AwsCli sts get-caller-identity --query Account --output text
if (-not $acct -or $acct -eq "None") { throw "aws identity check failed (profile '$AwsProfile')" }
$Bucket = "gamescope-capture-$acct"
$bucketArn = "arn:aws:s3:::$Bucket"
Say "aws account $acct, region $Region, bucket $Bucket"

function Get-SignPolicy {
    # the signer's rights: capture/* and capture-test/* only; never processing.json, never a delete
    $objs = @("$bucketArn/capture/*", "$bucketArn/capture-test/*")
    return @{
        Version   = "2012-10-17"
        Statement = @(
            @{ Sid = "Objects"; Effect = "Allow"; Resource = $objs
               Action = @("s3:PutObject", "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts", "s3:GetObject") },
            @{ Sid = "List"; Effect = "Allow"; Action = @("s3:ListBucket"); Resource = @($bucketArn)
               Condition = @{ StringLike = @{ "s3:prefix" = @("capture/*", "capture-test/*") } } },
            @{ Sid = "NotProcessing"; Effect = "Deny"; Action = @("s3:PutObject")
               Resource = @("$bucketArn/capture/*/processing.json", "$bucketArn/capture-test/*/processing.json") }
        )
    }
}

function Get-ExternalId {
    # the external id already in the signer role's trust policy, or "" when there is no signer role
    $have = Invoke-AwsCli iam list-roles --query "Roles[?RoleName=='$SIGNER'].RoleName" --output text
    if (-not $have -or $have -eq "None") { return "" }
    $doc = (Invoke-AwsCli iam get-role --role-name $SIGNER --query "Role.AssumeRolePolicyDocument" --output json) -join "`n" |
        ConvertFrom-Json
    foreach ($st in @($doc.Statement)) {
        $c = $st.Condition
        if ($c -and $c.StringEquals -and $c.StringEquals.'sts:ExternalId') { return [string]$c.StringEquals.'sts:ExternalId' }
    }
    return ""
}

function Setup-Bucket {
    Say "THE BUCKET"
    $have = Invoke-AwsCli s3api list-buckets --query "Buckets[?Name=='$Bucket'].Name" --output text
    if ($have -and $have -ne "None") { Say "  exists" }
    elseif (-not (Plan "create $Bucket in $Region")) {
        if ($Region -eq "us-east-1") { Invoke-AwsCli s3api create-bucket --bucket $Bucket | Out-Null }
        else { Invoke-AwsCli s3api create-bucket --bucket $Bucket --create-bucket-configuration "LocationConstraint=$Region" | Out-Null }
    }
    if (-not (Plan "block all public access")) {
        Invoke-AwsCli s3api put-public-access-block --bucket $Bucket --public-access-block-configuration `
            "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true" | Out-Null
    }
    if (-not (Plan "object ownership: bucket owner enforced")) {
        $f = JsonFile "ownership.json" @{ Rules = @(@{ ObjectOwnership = "BucketOwnerEnforced" }) }
        Invoke-AwsCli s3api put-bucket-ownership-controls --bucket $Bucket --ownership-controls $f | Out-Null
    }
    if (-not (Plan "default encryption SSE-S3 (not KMS: a part's ETag stays its MD5)")) {
        $f = JsonFile "encryption.json" @{ Rules = @(@{ ApplyServerSideEncryptionByDefault = @{ SSEAlgorithm = "AES256" } }) }
        Invoke-AwsCli s3api put-bucket-encryption --bucket $Bucket --server-side-encryption-configuration $f | Out-Null
    }
    if (-not (Plan "bucket policy: refuse every request without TLS")) {
        $f = JsonFile "bucket_policy.json" @{
            Version   = "2012-10-17"
            Statement = @(@{ Sid = "TlsOnly"; Effect = "Deny"; Principal = "*"; Action = "s3:*"
                             Resource = @($bucketArn, "$bucketArn/*")
                             Condition = @{ Bool = @{ "aws:SecureTransport" = "false" } } })
        }
        Invoke-AwsCli s3api put-bucket-policy --bucket $Bucket --policy $f | Out-Null
    }
    if (-not (Plan "lifecycle: abort unfinished multipart uploads after $ABORT_DAYS days (whole bucket)")) {
        $f = JsonFile "lifecycle.json" @{
            Rules = @(@{ ID = "abort-unfinished-uploads"; Status = "Enabled"; Filter = @{ Prefix = "" }
                         AbortIncompleteMultipartUpload = @{ DaysAfterInitiation = $ABORT_DAYS } })
        }
        Invoke-AwsCli s3api put-bucket-lifecycle-configuration --bucket $Bucket --lifecycle-configuration $f | Out-Null
    }
    Say "  capture-test/ needs nothing: S3 has no folders, the prefix exists once the first test file lands"
}

function Setup-Events {
    Say "THE EVENTS (capture/ only; capture-test/ never reaches the queue)"
    $url = Invoke-AwsCli sqs list-queues --queue-name-prefix $QUEUE --query "QueueUrls[?ends_with(@, '/$QUEUE')] | [0]" --output text
    if (-not $url -or $url -eq "None") {
        if (Plan "create queue $QUEUE (messages kept 14 days)") { return }
        $url = Invoke-AwsCli sqs create-queue --queue-name $QUEUE --query QueueUrl --output text
    } else { Say "  queue exists: $url" }
    $qArn = Invoke-AwsCli sqs get-queue-attributes --queue-url $url --attribute-names QueueArn --query "Attributes.QueueArn" --output text
    if (-not (Plan "queue policy: only this bucket's events may send; retention 14 days")) {
        $pol = @{
            Version   = "2012-10-17"
            Statement = @(@{ Sid = "S3Events"; Effect = "Allow"; Principal = @{ Service = "s3.amazonaws.com" }
                             Action = "sqs:SendMessage"; Resource = $qArn
                             Condition = @{ ArnEquals = @{ "aws:SourceArn" = $bucketArn }
                                            StringEquals = @{ "aws:SourceAccount" = $acct } } })
        }
        $f = JsonFile "queue_attrs.json" @{ Policy = ($pol | ConvertTo-Json -Depth 12 -Compress); MessageRetentionPeriod = "1209600" }
        Invoke-AwsCli sqs set-queue-attributes --queue-url $url --attributes $f | Out-Null
    }
    if (-not (Plan "S3 events on capture/: suffix manifest.json and suffix session.json -> $QUEUE")) {
        $cfg = @{ QueueConfigurations = @(
            @{ Id = "capture-manifest"; QueueArn = $qArn; Events = @("s3:ObjectCreated:*")
               Filter = @{ Key = @{ FilterRules = @(@{ Name = "prefix"; Value = "capture/" }, @{ Name = "suffix"; Value = "manifest.json" }) } } },
            @{ Id = "capture-session"; QueueArn = $qArn; Events = @("s3:ObjectCreated:*")
               Filter = @{ Key = @{ FilterRules = @(@{ Name = "prefix"; Value = "capture/" }, @{ Name = "suffix"; Value = "session.json" }) } } }
        ) }
        $f = JsonFile "notification.json" $cfg
        Invoke-AwsCli s3api put-bucket-notification-configuration --bucket $Bucket --notification-configuration $f | Out-Null
        Say "  (S3 put one s3:TestEvent message in the queue; the Console will skip it)"
    }
}

function Setup-Signer {
    Say "THE SIGNER"
    if (-not $ServerRoleArn) { throw "setup needs -ServerRoleArn: the IAM role the app team's API server runs under" }
    if (-not ($ServerRoleArn -match '^arn:aws:iam::(\d{12}):role/(.+)$')) { throw "not a role ARN: $ServerRoleArn" }
    $theirAcct, $theirPath = $Matches[1], $Matches[2]
    $f = JsonFile "sign_policy.json" (Get-SignPolicy)
    if ($theirAcct -eq $acct) {
        # their server is in our account: its own role gets the rights, no AssumeRole, no external id
        $name = ($theirPath -split "/")[-1]
        if (-not (Plan "their server is in our account: attach $SIGN_POLICY to its own role $name")) {
            Invoke-AwsCli iam put-role-policy --role-name $name --policy-name $SIGN_POLICY --policy-document $f | Out-Null
        }
        Say ""
        Say "SEND THE APP TEAM: their own role $name can now sign. Leave CAPTURE_S3_ROLE_ARN and CAPTURE_S3_EXTERNAL_ID unset."
        return
    }
    $ext = Get-ExternalId
    if (-not $ext) { $ext = [guid]::NewGuid().ToString() }
    $trust = JsonFile "signer_trust.json" @{
        Version   = "2012-10-17"
        Statement = @(@{ Effect = "Allow"; Principal = @{ AWS = $ServerRoleArn }; Action = "sts:AssumeRole"
                         Condition = @{ StringEquals = @{ "sts:ExternalId" = $ext } } })
    }
    $have = Invoke-AwsCli iam list-roles --query "Roles[?RoleName=='$SIGNER'].RoleName" --output text
    if ($have -and $have -ne "None") {
        if (-not (Plan "signer role exists: trust re-set to $ServerRoleArn (same external id)")) {
            Invoke-AwsCli iam update-assume-role-policy --role-name $SIGNER --policy-document $trust | Out-Null
        }
    } elseif (-not (Plan "create role $SIGNER trusting $ServerRoleArn (1-hour sessions: role chaining caps them anyway)")) {
        Invoke-AwsCli iam create-role --role-name $SIGNER --assume-role-policy-document $trust `
            --description "The capture app team's API server signs phone upload links into $Bucket" | Out-Null
    }
    if (-not (Plan "attach $SIGN_POLICY to $SIGNER (capture/* and capture-test/* only)")) {
        Invoke-AwsCli iam put-role-policy --role-name $SIGNER --policy-name $SIGN_POLICY --policy-document $f | Out-Null
    }
    Say ""
    Say "SEND THE APP TEAM (their server reads these two):"
    Say "  CAPTURE_S3_ROLE_ARN    = arn:aws:iam::${acct}:role/$SIGNER"
    Say "  CAPTURE_S3_EXTERNAL_ID = $ext"
    Say "Their server's role also needs, on THEIR side: sts:AssumeRole on arn:aws:iam::${acct}:role/$SIGNER"
}

function Show-All {
    Say "THE BUCKET"
    $have = Invoke-AwsCli s3api list-buckets --query "Buckets[?Name=='$Bucket'].Name" --output text
    if (-not $have -or $have -eq "None") { Say "  missing: run -Action setup"; return }
    Say ("  region:      " + (Invoke-AwsCli s3api get-bucket-location --bucket $Bucket --query LocationConstraint --output text))
    Say ("  public:      " + ((Invoke-AwsCli s3api get-public-access-block --bucket $Bucket --output json) -join " "))
    Say ("  encryption:  " + (Invoke-AwsCli s3api get-bucket-encryption --bucket $Bucket --query "ServerSideEncryptionConfiguration.Rules[0].ApplyServerSideEncryptionByDefault.SSEAlgorithm" --output text))
    Say ("  policy:      " + (Invoke-AwsCli s3api get-bucket-policy --bucket $Bucket --query Policy --output text))
    Say ("  lifecycle:   " + ((Invoke-AwsCli s3api get-bucket-lifecycle-configuration --bucket $Bucket --output json) -join " "))
    Say ("  events:      " + ((Invoke-AwsCli s3api get-bucket-notification-configuration --bucket $Bucket --output json) -join " "))
    Say "THE SIGNER"
    $ext = Get-ExternalId
    if ($ext) {
        Say "  CAPTURE_S3_ROLE_ARN    = arn:aws:iam::${acct}:role/$SIGNER"
        Say "  CAPTURE_S3_EXTERNAL_ID = $ext"
        Say ("  trusts:  " + (Invoke-AwsCli iam get-role --role-name $SIGNER --query "Role.AssumeRolePolicyDocument.Statement[0].Principal.AWS" --output text))
    } else { Say "  no $SIGNER role (none made yet, or their server is in our account)" }
}

function Check-Link {
    # THE FIRST REAL SIGNED LINK (addendum 4.1 - 4.3, 3.3)
    if (-not $Url) { throw "check-link needs -Url '<the signed link>' (single quotes: the link holds & and %)" }
    Add-Type -AssemblyName System.Web
    $u = [System.Uri]$Url
    $q = [System.Web.HttpUtility]::ParseQueryString($u.Query)
    $names = @($q.AllKeys | Where-Object { $_ })
    $script:ok = $true
    function Verdict($pass, $what) { if ($pass) { Say "  ok    $what" } else { Say "  FAIL  $what"; $script:ok = $false } }
    Verdict ($u.Scheme -eq "https") "https"
    Verdict ($u.Host -eq "$Bucket.s3.$Region.amazonaws.com") "regional virtual-hosted address ($($u.Host))"
    $key = [System.Uri]::UnescapeDataString($u.AbsolutePath.TrimStart("/"))
    Verdict ($key -like "capture/*" -or $key -like "capture-test/*") "key under capture/ or capture-test/ ($key)"
    $bad = @($names | Where-Object { $_ -like "x-amz-checksum*" -or $_ -like "x-amz-sdk-checksum-algorithm" })
    Verdict ($bad.Count -eq 0) "no SDK checksum parameters$(if ($bad.Count) { ': ' + ($bad -join ', ') })"
    Verdict ($q["X-Amz-Algorithm"] -eq "AWS4-HMAC-SHA256") "SigV4"
    Verdict ([string]$q["X-Amz-Credential"] -like "*/$Region/s3/aws4_request") "signed for $Region"
    $signed = [string]$q["X-Amz-SignedHeaders"]
    Verdict (($signed -split ";") -contains "content-md5") "Content-MD5 is a signed header ($signed)"
    $exp = 0; [void][int]::TryParse([string]$q["X-Amz-Expires"], [ref]$exp)
    Verdict ($exp -gt 0 -and $exp -le $LINK_MAX_S) "expires in $exp s (at most $LINK_MAX_S)"
    if ($q["X-Amz-Security-Token"]) { Say "  info  signed with temporary credentials (the role session)" }
    if ($names -contains "uploadId") { Say "  info  a multipart part link (partNumber $($q['partNumber']))" } else { Say "  info  a single-file link" }
    if ($script:ok) { Say "THE LINK PASSES" } else { Say "THE LINK FAILS: send the FAIL lines to the app team" }
}

function Check-Upload {
    # ONE RECORDING'S FOLDER AGAINST ITS manifest.json (addendum 7.2 test 9)
    if (-not $Prefix) { throw "check-upload needs -Prefix capture-test/<club>/<session>/<camera>/<runId>/" }
    $p = $Prefix.TrimEnd("/") + "/"
    $mf = Join-Path $tmp "manifest.json"
    Invoke-AwsCli s3 cp "s3://$Bucket/${p}manifest.json" $mf --only-show-errors | Out-Null
    $m = Get-Content -Raw -Encoding UTF8 $mf | ConvertFrom-Json
    Say "manifest: session $($m.sessionId), camera $($m.cameraId), run $($m.runId), $(@($m.files).Count) files"
    $ok = $true
    foreach ($fl in @($m.files)) {
        $size = Invoke-AwsCli s3api head-object --bucket $Bucket --key "$p$($fl.name)" --query ContentLength --output text
        $line = "{0,-18} {1,14} bytes" -f $fl.name, $size
        if ([int64]$size -ne [int64]$fl.size) { Say "  FAIL  $line, manifest says $($fl.size)"; $ok = $false; continue }
        if ($Sha) {
            $local = Join-Path $tmp $fl.name
            Invoke-AwsCli s3 cp "s3://$Bucket/$p$($fl.name)" $local --only-show-errors | Out-Null
            $h = (Get-FileHash -Algorithm SHA256 $local).Hash.ToLower()
            Remove-Item $local -Force
            if ($h -ne ([string]$fl.sha256).ToLower()) { Say "  FAIL  $line, SHA-256 differs"; $ok = $false; continue }
            Say "  ok    $line, SHA-256 matches"
        } else { Say "  ok    $line" }
    }
    if ($ok) { Say "THE UPLOAD MATCHES ITS MANIFEST$(if (-not $Sha) { ' (sizes; add -Sha for SHA-256)' })" } else { Say "THE UPLOAD DOES NOT MATCH" }
}

switch ($Action) {
    "setup"        { Setup-Bucket; Setup-Events; Setup-Signer }
    "show"         { Show-All }
    "check-link"   { Check-Link }
    "check-upload" { Check-Upload }
    "list-test"    { Invoke-AwsCli s3 ls "s3://$Bucket/capture-test/" --recursive --human-readable --summarize }
}
