"""Explicit B2 local consent attestation. NOT a WebAuthn/device signature.

The current Windows user can access the DPAPI application key. This attests what
the trusted Broker observed, not independently verifiable hardware user presence.
"""
import base64
import hashlib
import hmac
import json
from datetime import datetime,timezone
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import ec,utils
from agent_lab.ipc_wire_primitives import canonical_json_bytes as C
from agent_lab.owner_identity_assertion import OwnerAssertionError,VerifiedOwnerAssertion,P256_ORDER,_utc,_pairs

PROFILE='B2_USER_CONSENT_V1'
CONTRACT='ai-tax-agent.b2-local-consent/1'
DOMAIN=b'AI-TAX-AGENT\0B2-LOCAL-CONSENT\0V1\0'
FIELDS={'contract','profile','purpose','challenge','nonce','owner_id','deployment_id','store_id','issued_at','expires_at','verified_at'}

class NativeConsentError(OwnerAssertionError):
    """Closed, non-sensitive diagnostics; never a successful consent proof."""
    CODES=frozenset({'B2_CONSENT_TIMEOUT','B2_CONSENT_UNAVAILABLE','B2_CONSENT_WINDOW_CLOSED',
        'B2_CONSENT_NOT_VERIFIED','B2_CONSENT_TRANSPORT_ERROR','B2_CONSENT_RESULT_INVALID',
        'B2_CONSENT_AUTHORIZATION_REJECTED'})
    def __init__(self,code):
        if code not in self.CODES:raise ValueError('closed native consent diagnostic required')
        self.code=code
        super().__init__(code)

def public_bytes(key):
    if hasattr(key,'public_key'):key=key.public_key()
    return key.public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)

def attestation(key,*,challenge,context,verified_at,purpose):
    """Role-private signature primitive; native Broker owns actual verification."""
    body=dict(contract=CONTRACT,profile=PROFILE,purpose=purpose,challenge='sha256:'+challenge.hex(),
        **{k:context[k] for k in ('nonce','owner_id','deployment_id','store_id','issued_at','expires_at')},
        verified_at=verified_at.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ'))
    r,s=utils.decode_dss_signature(key.sign(DOMAIN+C(body),ec.ECDSA(hashes.SHA256(),deterministic_signing=True)))
    return dict(local_consent=C({**body,'signature':base64.b64encode(utils.encode_dss_signature(r,min(s,P256_ORDER-s))).decode()}))

def verify(*,challenge,context,enrollment,now,purpose,local_consent,check_lease=True):
    if type(local_consent) is not bytes or not 1<=len(local_consent)<=4096:raise OwnerAssertionError('bounded B2 consent proof required')
    try:proof=json.loads(local_consent,object_pairs_hook=_pairs)
    except (ValueError,UnicodeError,RecursionError):raise OwnerAssertionError('invalid B2 consent proof') from None
    if type(proof) is not dict or set(proof)!=FIELDS|{'signature'} or C(proof)!=local_consent:raise OwnerAssertionError('closed canonical B2 consent proof required')
    body={k:proof[k] for k in FIELDS}
    expected=dict(contract=CONTRACT,profile=PROFILE,purpose=purpose,challenge='sha256:'+challenge.hex(),
        **{k:context[k] for k in ('nonce','owner_id','deployment_id','store_id','issued_at','expires_at')})
    if any(body[k]!=v for k,v in expected.items()) or enrollment.owner_id!=context['owner_id']:
        raise OwnerAssertionError('B2 consent scope substitution')
    if not hmac.compare_digest(enrollment.credential_id,hashlib.sha256(DOMAIN+enrollment.public_key_der).digest()):raise OwnerAssertionError('B2 consent key identity mismatch')
    if not 0<(_utc(body['expires_at'])-_utc(body['issued_at'])).total_seconds()<=300 or not _utc(body['issued_at'])<=_utc(body['verified_at'])<_utc(body['expires_at']):raise OwnerAssertionError('invalid B2 consent verification time')
    if check_lease and (not isinstance(now,datetime) or now.utcoffset() is None or not _utc(body['verified_at'])<=now<_utc(body['expires_at'])):raise OwnerAssertionError('B2 consent expired')
    try:
        sig=base64.b64decode(proof['signature'],validate=True);r,s=utils.decode_dss_signature(sig)
        if not 0<r<P256_ORDER or not 0<s<=P256_ORDER//2 or utils.encode_dss_signature(r,s)!=sig:raise ValueError()
        key=serialization.load_der_public_key(enrollment.public_key_der)
        if not isinstance(key,ec.EllipticCurvePublicKey) or not isinstance(key.curve,ec.SECP256R1):raise ValueError()
        key.verify(sig,DOMAIN+C(body),ec.ECDSA(hashes.SHA256()))
    except Exception:raise OwnerAssertionError('B2 consent signature denied') from None
    return VerifiedOwnerAssertion('sha256:'+challenge.hex(),'sha256:'+hashlib.sha256(DOMAIN+local_consent).hexdigest(),context['nonce'],0)

def verify_native(message):
    """Windows desktop HWND interop; native result only, never a CLI boolean.

    Existing inbox Windows PowerShell/.NET WinRT is used without installation.
    Sensitive review text travels over stdin, not process arguments or logs.
    """
    import os,subprocess,sys
    if sys.platform!='win32' or type(message) is not str or not 1<=len(message)<=12000:raise OwnerAssertionError('bounded interactive Windows consent required')
    # A visible owned window is required by Microsoft's desktop WinRT contract.
    script=r'''
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
Add-Type -AssemblyName System.Windows.Forms
Add-Type @'
using System;
using System.Runtime.InteropServices;
[ComImport,Guid("39E050C3-4E74-441A-8DC0-B81104DF949C"),InterfaceType(ComInterfaceType.InterfaceIsIInspectable)]
public interface B2ConsentInterop {
 [return:MarshalAs(UnmanagedType.IInspectable)] object RequestVerificationForWindowAsync(IntPtr hwnd,[MarshalAs(UnmanagedType.HString)] string message,ref Guid iid);
}
public static class B2ConsentDesktop {
 public static void Check(object factory) { var api=(B2ConsentInterop)factory; }
 public static object Request(object factory,IntPtr hwnd,string message,Guid iid) { return ((B2ConsentInterop)factory).RequestVerificationForWindowAsync(hwnd,message,ref iid); }
}
'@
$u=[Windows.Security.Credentials.UI.UserConsentVerifier,Windows.Security.Credentials.UI,ContentType=WindowsRuntime]
$r=[Windows.Security.Credentials.UI.UserConsentVerificationResult,Windows.Security.Credentials.UI,ContentType=WindowsRuntime]
$a=[Windows.Security.Credentials.UI.UserConsentVerifierAvailability,Windows.Security.Credentials.UI,ContentType=WindowsRuntime]
$asTask=[System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {$_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'} | Select-Object -First 1
$available=$asTask.MakeGenericMethod($a).Invoke($null,@($u::CheckAvailabilityAsync())).GetAwaiter().GetResult()
if ($available.ToString() -ne 'Available') {exit 3}
$form=New-Object System.Windows.Forms.Form
$form.Text='AI-Tax-Agent — B2 Owner verification'
$form.Width=620;$form.Height=150;$form.StartPosition='CenterScreen';$form.TopMost=$true
$label=New-Object System.Windows.Forms.Label;$label.Text='Complete Windows Security verification. Closing cancels authorization.';$label.Dock='Fill';$form.Controls.Add($label)
try {
 $form.Show();$form.Activate();[System.Windows.Forms.Application]::DoEvents()
 $factory=[System.Runtime.InteropServices.WindowsRuntime.WindowsRuntimeMarshal]::GetActivationFactory($u)
 [B2ConsentDesktop]::Check($factory)
 $iid=[Windows.Foundation.IAsyncOperation[Windows.Security.Credentials.UI.UserConsentVerificationResult]].GUID
 $message=[System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('__MESSAGE__'))
 $operation=[B2ConsentDesktop]::Request($factory,$form.Handle,$message,$iid)
 $task=$asTask.MakeGenericMethod($r).Invoke($null,@($operation))
 while (-not $task.IsCompleted) {if (-not $form.Visible) {exit 4};[System.Windows.Forms.Application]::DoEvents();Start-Sleep -Milliseconds 50}
 if ($task.GetAwaiter().GetResult().ToString() -ne 'Verified') {exit 5}
 [Console]::Write('B2_NATIVE_VERIFIED')
} finally {$form.Dispose()}
'''.replace('__MESSAGE__',base64.b64encode(message.encode()).decode())
    executable=os.path.join(os.environ['SystemRoot'],'System32','WindowsPowerShell','v1.0','powershell.exe')
    try:
        result=subprocess.run([executable,'-NoLogo','-NoProfile','-STA','-Command','& ([scriptblock]::Create([Console]::In.ReadToEnd()))'],input=script.encode('utf-8'),capture_output=True,timeout=180)
    except subprocess.TimeoutExpired:raise NativeConsentError('B2_CONSENT_TIMEOUT') from None
    except OSError:raise NativeConsentError('B2_CONSENT_UNAVAILABLE') from None
    if result.returncode!=0:
        raise NativeConsentError({3:'B2_CONSENT_UNAVAILABLE',4:'B2_CONSENT_WINDOW_CLOSED',5:'B2_CONSENT_NOT_VERIFIED'}.get(result.returncode,'B2_CONSENT_TRANSPORT_ERROR'))
    if result.stdout.strip()!=b'B2_NATIVE_VERIFIED':raise NativeConsentError('B2_CONSENT_RESULT_INVALID')
