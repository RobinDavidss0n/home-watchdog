import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from update_alert import (DSA_URL, KEV_URL, MAX_LINES, PSA_URL, advisory_is_open, check, find_problems,
                          format_message, is_new_release, latest_proxmox_advisories, load_state, main, notify,
                          parse_debian_advisories, parse_proxmox_advisories, parse_report,
                          pending_debian_advisories, read_env, save_state, to_tell, wanted_scores,
                          why_serious)

REPORT = """RELEASE trixie
KERNEL 7.0.14-26-pve
INSTALLED pve-manager 9.2.24
INSTALLED libnss3 2:3.110-1+deb13u4
INSTALLED qemu-server 9.2.2
PENDING libnss3 2:3.110-1+deb13u4 2:3.110-1+deb13u5 nss
PENDING vim-tiny 2:9.1.1230-2 2:9.1.1230-2+deb13u1 vim
PENDING vim-common 2:9.1.1230-2 2:9.1.1230-2+deb13u1 vim
PENDING openssh-server 1:10.0p1-7 1:10.0p1-7+deb13u1 openssh
"""

DSA_LIST = """[01 Nov 2026] DSA-6600-1 vim - security update
\t{CVE-2026-1111 CVE-2026-2222}
\t[trixie] - vim 2:9.1.1230-2+deb13u1
[31 Oct 2026] DSA-6599-1 nss - security update
\t[trixie] - nss 2:3.110-1+deb13u5
[30 Oct 2026] DSA-6598-1 nss - security update
\t{CVE-2026-3333}
\t[trixie] - nss 2:3.110-1+deb13u3
[29 Oct 2026] DSA-6597-1 openssh - security update
\t{CVE-2026-4444}
\t[trixie] - openssh 1:10.0p1-7+deb13u1
[28 Oct 2026] DSA-6596-1 bookworm-only - security update
\t{CVE-2026-5555}
\t[bookworm] - bookworm-only 1.0
"""

PAGE = """
<article><div class="bbWrapper"><b>Subject</b>: PSA-2026-00080-1: kernel TCP Use-After-Free (CVE-2026-98432)&#8203;<br />
<b>Advisory date</b>: 2026-10-31<br />
<b>Fixed in</b>: proxmox-kernel-7.0.14-25-pve(-signed)<br />
<br />
<b>References</b>: CVE-2026-98432</div></article>
<article><div class="bbWrapper"><b>Subject</b>: PSA-2026-00079-1: Missing shell quoting<br />
<b>Details</b>: a crafted URL.<br />
<b>Fixed in</b>:<br />
- pve-manager &gt;= 9.2.24</div></article>
<article><div class="bbWrapper"><b>Subject</b>: PSA-2026-00081-1: Auth problem<br />
<b>Details</b>: allowed an unauthenticated attacker in.<br />
<b>Fixed in</b>:<br />
- qemu-server &gt;= 9.2.3<br />
- libpve-access-control &gt;= 9.0.1</div></article>
<article><div class="bbWrapper">Thanks for the fix!</div></article>
"""

# Proxmox's own post, without the line that thanks its finders: no CVE and none of NO_LOGIN_WORDS
PAM_POST = """<h3 class="bbHeading"><a class="u-anchorTarget" name="-subject-psa-2026-00141-1-pam-authentication-error-handling"></a>Subject: PSA-2026-00141-1: PAM authentication error handling&#8203;<a class="hoverLink" href="#-subject-psa-2026-00141-1-pam-authentication-error-handling" title="Permanent link"></a></h3><br />
<b>Advisory date</b>: 2026-12-22<br />
<br />
<b>Packages</b>: libpve-access-control<br />
<br />
<b>Details</b>:<br />
<br />
Missing handling of some error conditions during PAM authentication might allow an attacker to obtain an authentication ticket for arbitrary enabled users in the PAM realm.<br />
<br />
<b>Fixed in</b>:<br />
- libpve-access-control &gt;= 9.2.6"""

# Proxmox's own posts with their fix under "Fixed:", in each way it was written before "Fixed in:". Links, paragraphs
# that name no version and the lines that thank the finders are left out.
FIXED_ON_THE_HEADING_LINE = """<b>Subject</b>: PSA-2026-00002-1: Authenticated Remote Code Execution via shell injection<br />
<b>Advisory date</b>: 2026-01-13<br />
<br />
<b>Packages</b>: pve-manager<br />
<br />
<b>Fixed</b>: pve-manager &gt;= 8.4.16 (Proxmox VE 8), pve-manager &gt;= 9.1.4 (Proxmox VE 9)<br />
<br />
<b>References</b>: Advisories PSA-2026-00001-1, PSA-2026-00003-1, and PSA-2026-00004-1 all address similar issues in other Proxmox projects."""

FIXED_WITHOUT_A_SIGN = """<b>Subject</b>: PSA-2026-00006-1: User Enumeration Vulnerability in Proxmox VE API Token Authentication<br />
<b>Packages</b>: pve-manager<br />
<br />
<b>Fixed</b>:<br />
- pve-manager 9.1.5 (PVE 9.x)<br />
- pve-manager 8.4.17 (PVE 8.x)"""

FIXED_IN_KERNELS = """<b>Subject</b>: PSA-2026-00010-1: &quot;Crackarmor&quot; apparmor vulnerabilities<br />
<b>Fixed</b>:<br />
- proxmox-kernel-6.8.12-20-pve(-signed) (Bookworm based releases)<br />
- proxmox-kernel-6.14.11-6-bpo12-pve(-signed) (Bookworm based releases)<br />
- proxmox-kernel-6.14.11-6-pve(-signed) (Trixie based releases)<br />
- proxmox-kernel-6.17.13-2-pve(-signed) (Trixie based releases)<br />
<br />
<b>References</b>:<br />
- https://cdn2.qualys.com/advisory/2026/03/10/crack-armor.txt (Qualys advisory)"""

FIXED_WITH_SEVERAL_ON_A_LINE = """<b>Subject</b>: PSA-2026-00014-1: Multiple VNC related issues<br />
<b>Packages</b>: qemu-server, pve-manager, pve-container<br />
<br />
- the VNC connection must be established with TLS enabled<br />
<br />
<b>Fixed</b>:<br />
- pve-manager &gt;= 9.1.9, qemu-server &gt;= 9.1.7, pve-container &gt;= 6.1.3 (PVE 9.x)<br />
- pve-manager &gt;= 8.4.19, qemu-server &gt;= 8.4.7, pve-container &gt;= 5.3.4 (PVE 8.x)"""

FIXED_WITH_A_COMMA_AFTER = """<b>Subject</b>: PSA-2026-00015-1: Missing HA permission checks when auto-adding guest on create/restore<br />
<b>Fixed</b>:<br />
- qemu-server &gt;= 9.1.8, (PVE 9.x)<br />
- pve-container &gt;= 6.1.4 (PVE 9.x)"""

FIXED_IN_KERNELS_AND_PACKAGES = """<b>Subject</b>: PSA-2026-00018-1: &quot;copy.fail&quot; local privilege escalation via AF_ALG socket<br />
<b>Mitigations</b>:<br />
<br />
Fixed kernel packages are available for the affected kernel series, see below for details.<br />
<br />
<b>Not affected</b>:<br />
- proxmox-kernel-7.0.0-*-pve (PVE 9.x, PBS 4.x, PDM 1.x, PMG 9.x)<br />
<br />
<b>Fixed</b>:<br />
- proxmox-kernel-6.17.13-6-pve or later (PVE 9.x, PBS 4.x, PDM 1.x, PMG 9.x)<br />
- proxmox-kernel-6.14.11-7-pve or later (PVE 9.x, PBS 4.x, PDM 1.x, PMG 9.x)<br />
- proxmox-kernel-6.14.11-7-bpo12-pve or later (PVE 8.x, PBS 3.x, PMG 8.x)<br />
- proxmox-kernel-6.8.12-22-pve or later (PVE 8.x, PBS 3.x, PMG 8.x)<br />
- pve-container &gt;= 6.1.5 (PVE 9.x)<br />
- pve-container &gt;= 5.3.5 (PVE 8.x)<br />
<br />
<b>References</b>:<br />
- CVE-2026-31431"""

FIX_NOT_OUT_YET = """<b>Subject</b>: PSA-2026-00019-1: &quot;DirtyFrag&quot; Local Privilege Escalation<br />
<b>Fixed</b>:<br />
<br />
A second advisory will be published with the fixed kernel versions once they are available.<br />
<br />
<b>References</b>:<br />
- CVE-2026-43284"""

FIXED_WITH_THE_WORD_VERSION = """<b>Subject</b>: PSA-2024-00010-1: Proxmox VE iSCSI plugin volume path confusion<br />
<b>Packages</b>: libpve-storage-perl<br />
<br />
<b>Fixed</b>:<br />
- libpve-storage-perl version 8.2.6<br />
<br />
<b>References</b>: None"""

FIXED_IN_KERNELS_BY_THEIR_OLD_NAME = """<b>Subject</b>: PSA-2024-00008-1: kernel: DoS via short ethernet frames over tun/tap interfaces<br />
<b>Fixed</b>:<br />
- proxmox-kernel-6.8.8-4-pve or later (for the 6.8 kernel series in Proxmox VE 8)<br />
- proxmox-kernel-6.5.13-6-pve or later (for the 6.5 kernel series in Proxmox VE 8)<br />
- pve-kernel-5.15.158-2-pve or any later 5.15 based package (for Proxmox VE 7)<br />
<br />
<b>References</b>:<br />
- CVE-2024-41090: missing verification for short frame in tap device"""

LOGIN_PACKAGE_UNDER_FIXED = """<b>Subject</b>: PSA-2024-00004-1: LDAP: missing schema validation for synced attributes<br />
<b>Package(s)</b>: libpve-access-control<br />
<br />
<b>Fixed</b>:<br />
- libpve-access-control &gt;= 8.1.1 (Proxmox Virtual Environment 8.x)<br />
- libpve-access-control &gt;= 7.4.3 (Proxmox Virtual Environment 7.x)"""

KEV_LIST = json.dumps({"vulnerabilities": [{"cveID": "CVE-2026-2222"}]})
TODAY = date(2026, 11, 2)


def host():
    return parse_report(REPORT)


def debian():
    return pending_debian_advisories(parse_debian_advisories(DSA_LIST, "trixie"), host())


def post(text):
    return f'<article><div class="bbWrapper">{text}</div></article>'


def advisory_post(number):
    return post(f"<b>Subject</b>: PSA-2026-{number:05}-1: Something")


class ParseTests(unittest.TestCase):

    def test_report(self):
        parsed = host()

        self.assertEqual(parsed["release"], "trixie")
        self.assertEqual(parsed["kernel"], "7.0.14-26-pve")
        self.assertEqual(parsed["pending"]["libnss3"]["source"], "nss")
        self.assertEqual(parsed["pending"]["libnss3"]["new"], "2:3.110-1+deb13u5")

    def test_debian_advisories_for_this_release_only(self):
        advisories = parse_debian_advisories(DSA_LIST, "trixie")

        self.assertEqual([a["id"] for a in advisories], ["DSA-6600-1", "DSA-6599-1", "DSA-6598-1", "DSA-6597-1"])
        self.assertEqual(advisories[0]["cves"], ["CVE-2026-1111", "CVE-2026-2222"])
        self.assertEqual(advisories[1]["cves"], [])

    def test_pending_advisories_skip_what_is_installed_and_repeat_no_source(self):
        self.assertEqual(sorted(a["id"] for a in debian()), ["DSA-6597-1", "DSA-6599-1", "DSA-6600-1"])

    def test_proxmox_advisories_skip_replies(self):
        self.assertEqual([a["id"] for a in parse_proxmox_advisories(PAGE)],
                         ["PSA-2026-00080-1", "PSA-2026-00079-1", "PSA-2026-00081-1"])

    def test_proxmox_advisory_fix_written_in_words(self):
        page = ('<article><div class="bbWrapper"><b>Subject</b>: PSA-2026-00043-1: Authentication bypass<br />'
                '<b>Fixed in</b>: libpve-access-control 8.0.4 (released 2023-07-20) and all later versions. '
                'No supported Proxmox VE release is affected.<br /><b>Details</b>: pam 2 retries.</div></article>')
        advisory = parse_proxmox_advisories(page)[0]
        report = host()
        report["installed"]["libpve-access-control"] = "9.0.1"

        self.assertEqual(advisory["fixed"], [("libpve-access-control", "8.0.4")])
        self.assertFalse(advisory_is_open(advisory, report))

    def test_proxmox_advisory_fields(self):
        kernel, shell, auth = parse_proxmox_advisories(PAGE)

        self.assertEqual(kernel["cves"], ["CVE-2026-98432"])
        self.assertEqual(kernel["kernels"], ["7.0.14-25"])
        self.assertEqual(kernel["title"], "kernel TCP Use-After-Free (CVE-2026-98432)")
        self.assertEqual(shell["fixed"], [("pve-manager", "9.2.24")])
        self.assertFalse(shell["no_login"])
        self.assertTrue(auth["no_login"])


class OpenTests(unittest.TestCase):

    def setUp(self):
        self.host = host()
        self.kernel, self.shell, self.auth = parse_proxmox_advisories(PAGE)

    def test_kernel_already_newer_is_closed(self):
        self.assertFalse(advisory_is_open(self.kernel, self.host))

    def test_kernel_older_is_open(self):
        self.host["kernel"] = "7.0.14-5-pve"
        self.assertTrue(advisory_is_open(self.kernel, self.host))

    def test_kernel_of_another_branch_is_ignored(self):
        self.assertFalse(advisory_is_open({**self.kernel, "kernels": ["6.8.12-41"]}, self.host))

    def test_package_at_the_fixed_version_is_closed(self):
        self.assertFalse(advisory_is_open(self.shell, self.host))

    def test_package_below_the_fixed_version_is_open(self):
        self.assertTrue(advisory_is_open(self.auth, self.host))

    def test_advisory_without_readable_fix_counts_as_open(self):
        self.assertTrue(advisory_is_open({**self.shell, "fixed": [], "kernels": []}, self.host))

    def test_package_not_installed_is_closed(self):
        self.assertFalse(advisory_is_open({**self.shell, "fixed": [("proxmox-backup-server", "9.0")]}, self.host))


class FixedHeadingTests(unittest.TestCase):
    """Where an advisory's fix is read from: the list under "Fixed:" or "Fixed in:", and nothing else."""

    def test_a_fix_under_fixed_is_read_and_closes_the_advisory_once_installed(self):
        six_17, seven_0 = "6.17.13-6-pve", "7.0.14-36-pve"

        for name, text, fixed, kernels, old, current in (
            ("on the heading's line", FIXED_ON_THE_HEADING_LINE,
             [("pve-manager", "8.4.16"), ("pve-manager", "9.1.4")], [],
             (seven_0, {"pve-manager": "9.1.3"}), (seven_0, {"pve-manager": "9.1.4"})),
            ("without >=", FIXED_WITHOUT_A_SIGN,
             [("pve-manager", "9.1.5"), ("pve-manager", "8.4.17")], [],
             (seven_0, {"pve-manager": "9.1.4"}), (seven_0, {"pve-manager": "9.1.5"})),
            ("with the word version", FIXED_WITH_THE_WORD_VERSION,
             [("libpve-storage-perl", "8.2.6")], [],
             (seven_0, {"libpve-storage-perl": "8.2.5"}), (seven_0, {"libpve-storage-perl": "8.2.6"})),
            ("in kernels", FIXED_IN_KERNELS,
             [], ["6.8.12-20", "6.14.11-6", "6.17.13-2"],
             ("6.17.13-1-pve", {}), ("6.17.13-2-pve", {})),
            ("several on a line", FIXED_WITH_SEVERAL_ON_A_LINE,
             [("pve-manager", "9.1.9"), ("qemu-server", "9.1.7"), ("pve-container", "6.1.3"),
              ("pve-manager", "8.4.19"), ("qemu-server", "8.4.7"), ("pve-container", "5.3.4")], [],
             (seven_0, {"pve-manager": "9.1.9", "qemu-server": "9.1.7", "pve-container": "6.1.2"}),
             (seven_0, {"pve-manager": "9.1.9", "qemu-server": "9.1.7", "pve-container": "6.1.3"})),
            ("a comma after the version", FIXED_WITH_A_COMMA_AFTER,
             [("qemu-server", "9.1.8"), ("pve-container", "6.1.4")], [],
             (seven_0, {"qemu-server": "9.1.7"}), (seven_0, {"qemu-server": "9.1.8"})),
            ("in kernels and packages, the package old", FIXED_IN_KERNELS_AND_PACKAGES,
             [("pve-container", "6.1.5"), ("pve-container", "5.3.5")], ["6.17.13-6", "6.14.11-7", "6.8.12-22"],
             (six_17, {"pve-container": "6.1.4"}), (six_17, {"pve-container": "6.1.5"})),
            ("in kernels and packages, the kernel old", FIXED_IN_KERNELS_AND_PACKAGES,
             [("pve-container", "6.1.5"), ("pve-container", "5.3.5")], ["6.17.13-6", "6.14.11-7", "6.8.12-22"],
             ("6.17.13-5-pve", {"pve-container": "6.1.5"}), (seven_0, {"pve-container": "6.1.5"})),
        ):
            with self.subTest(name):
                advisory, = parse_proxmox_advisories(post(text))

                self.assertEqual(advisory["fixed"], fixed)
                self.assertEqual(advisory["kernels"], kernels)
                self.assertTrue(advisory_is_open(advisory, {"kernel": old[0], "installed": old[1]}))
                self.assertFalse(advisory_is_open(advisory, {"kernel": current[0], "installed": current[1]}))

    def test_an_advisory_that_names_no_fixed_version_yet_counts_as_open(self):
        advisory, = parse_proxmox_advisories(post(FIX_NOT_OUT_YET))

        self.assertEqual((advisory["fixed"], advisory["kernels"]), ([], []))
        self.assertTrue(advisory_is_open(advisory, host()))

    def test_a_dated_edit_note_is_not_read_as_a_fix(self):
        """Proxmox ends some posts with one; read as a package no host has, it would close an advisory without a fix."""
        advisory, = parse_proxmox_advisories(post(
            "<b>Subject</b>: PSA-2026-00200-1: Something<br />\n<b>Fixed</b>:<br />\n"
            "A second advisory will be published with the fixed kernel versions once they are available.<br />\n"
            "<br />\nEdit 2026-12-14: expand reporter credit"))

        self.assertEqual((advisory["fixed"], advisory["kernels"]), ([], []))
        self.assertTrue(advisory_is_open(advisory, host()))

    def test_a_kernel_fix_is_read_also_by_the_old_package_name(self):
        advisory, = parse_proxmox_advisories(post(FIXED_IN_KERNELS_BY_THEIR_OLD_NAME))

        self.assertEqual(advisory["kernels"], ["6.8.8-4", "6.5.13-6", "5.15.158-2"])
        self.assertTrue(advisory_is_open(advisory, {"kernel": "5.15.158-1-pve", "installed": {}}))
        self.assertFalse(advisory_is_open(advisory, {"kernel": "5.15.158-2-pve", "installed": {}}))

    def test_versions_outside_the_list_of_fixes_are_not_read(self):
        fix = "<b>Fixed</b>:<br />\n- qemu-server &gt;= 9.2.3<br />\n"

        for name, text in (
            ("the word inside the details", f"The log says Fixed: pve-manager 9.1.0 here.<br />\n{fix}"),
            ("Fixed in: inside the details", f"The log says Fixed in: pve-manager 9.1.0 here.<br />\n{fix}"),
            ("a sentence that starts with it", f"Fixed packages are out, pve-manager 9.1.0 is not.<br />\n{fix}"),
            ("what is not fixed, before", f"<b>Not Fixed</b>:<br />\n- pve-manager 9.1.0<br />\n{fix}"),
            ("what is not fixed, after", f"{fix}<b>Not Fixed</b>:<br />\n- pve-manager 9.1.0"),
            ("what is not fixed, after, in lower case", f"{fix}<b>Not fixed</b>:<br />\n- pve-manager 9.1.0"),
            ("what is not affected, after", f"{fix}<b>Not affected</b>:<br />\n- proxmox-kernel-7.0.0-1-pve"),
            ("details after", f"{fix}<b>Details</b>:<br />\npve-manager 9.1.0 broke it."),
            ("references after", f"{fix}<b>References</b>:<br />\n- pve-manager 9.1.0"),
        ):
            with self.subTest(name):
                advisory, = parse_proxmox_advisories(post(f"<b>Subject</b>: PSA-2026-00200-1: Something<br />\n{text}"))

                self.assertEqual(advisory["fixed"], [("qemu-server", "9.2.3")])
                self.assertEqual(advisory["kernels"], [])

    def test_a_second_list_of_fixes_after_the_details_is_read_too(self):
        advisory, = parse_proxmox_advisories(post(
            "<b>Subject</b>: PSA-2026-00200-1: Something<br />\n<b>Fixed</b>: qemu-server &gt;= 9.2.3<br />\n"
            "<b>Details</b>: pam 2 retries.<br />\n<b>Fixed in</b>:<br />\n- pve-manager &gt;= 9.2.25"))

        self.assertEqual(advisory["fixed"], [("qemu-server", "9.2.3"), ("pve-manager", "9.2.25")])


class FilterTests(unittest.TestCase):

    CRITICAL = {"score": 9.8, "vector": "NETWORK"}

    def test_severity_rule(self):
        scores = {"CVE-1": self.CRITICAL,
                  "CVE-2": {"score": 9.8, "vector": "LOCAL"},
                  "CVE-3": {"score": 8.9, "vector": "NETWORK"}}

        self.assertIn("CVSS 9.8", why_serious(["CVE-1"], set(), scores))
        self.assertIsNone(why_serious(["CVE-2", "CVE-3", "CVE-4"], set(), scores))
        self.assertIn("exploited", why_serious(["CVE-2"], {"CVE-2"}, scores))

    def test_ordinary_updates_stay_silent(self):
        self.assertEqual(find_problems(host(), debian(), [], set(), {}), {})

    def test_a_critical_score_is_not_enough_for_an_ordinary_package(self):
        self.assertEqual(find_problems(host(), debian(), [], set(), {"CVE-2026-1111": self.CRITICAL}), {})

    def test_a_critical_score_counts_for_a_network_facing_package(self):
        problems = find_problems(host(), debian(), [], set(), {"CVE-2026-4444": self.CRITICAL})

        self.assertIn("openssh", problems["DSA-6597-1"])

    def test_an_exploited_cve_counts_for_any_package(self):
        problems = find_problems(host(), debian(), [], {"CVE-2026-2222"}, {})

        self.assertIn("vim: CVE-2026-2222 is actively exploited", problems["DSA-6600-1"])

    def test_open_advisory_needing_no_login_is_told(self):
        _, _, auth = parse_proxmox_advisories(PAGE)

        self.assertEqual(find_problems(host(), [], [auth], set(), {}),
                         {"PSA-2026-00081-1": "Auth problem: needs no login (PSA-2026-00081-1)"})

    def test_release_jump(self):
        self.assertTrue(is_new_release("9.2.24", "9.3.1"))
        self.assertTrue(is_new_release("9.2.24", "10.0.1"))
        self.assertFalse(is_new_release("9.2.24", "9.2.25"))

        report = host()
        report["pending"]["pve-manager"] = {"old": "9.2.24", "new": "9.3.1", "source": "pve-manager"}
        self.assertIn("release-9.3.1", find_problems(report, [], [], set(), {}))

    def test_only_cves_that_can_matter_cost_a_request(self):
        kernel, _, _ = parse_proxmox_advisories(PAGE)

        self.assertEqual(wanted_scores(debian(), [kernel], {}, set()), ["CVE-2026-4444", "CVE-2026-98432"])
        self.assertEqual(wanted_scores(debian(), [kernel], {"CVE-2026-4444": {}}, {"CVE-2026-98432"}), [])


class LoginHoleTests(unittest.TestCase):
    """Proxmox advisories that open the login, from the forum's page to the message."""

    def problems(self, text, installed, exploited=frozenset(), scores=None):
        """What is told on a host with only these packages, {name: version}."""
        report = {**host(), "installed": installed}
        advisories = parse_proxmox_advisories(post(text))
        still_open = [advisory for advisory in advisories if advisory_is_open(advisory, report)]

        return find_problems(report, [], still_open, exploited, scores or {})

    def advisory(self, details, fixed="qemu-server &gt;= 9.2.3"):
        return (f"<b>Subject</b>: PSA-2026-00200-1: Something<br />\n<b>Details</b>:<br />\n{details}<br />\n"
                f"<b>Fixed in</b>:<br />\n- {fixed}")

    def test_a_way_to_a_login_ticket_is_told_until_its_fix_is_installed(self):
        told = {"PSA-2026-00141-1": "PAM authentication error handling: may let someone in without the password "
                                    "(PSA-2026-00141-1)"}

        for installed, expected in (("9.2.2", told), ("9.2.5", told), ("9.2.6", {}), ("9.3.0", {})):
            with self.subTest(installed):
                self.assertEqual(self.problems(PAM_POST, {"libpve-access-control": installed}), expected)

    def test_an_attacker_getting_a_ticket_is_told_however_it_is_written(self):
        for details in ("This might allow an attacker to obtain an authentication ticket.",
                        "An attacker could get a login ticket for any user.",
                        "An attacker can forge a session ticket.",
                        "An attacker, once on the network, can get an authentication ticket.",
                        "Attackers could forge valid authentication tickets.",
                        "This allowed an attacker with Sys.Audit on / to obtain another user's login ticket.",
                        "This allowed an attacker to obtain another user’s login ticket.",
                        "An attacker could get a valid and unexpired login ticket.",
                        "A weak key let an attacker succeed in forging authentication tickets.",
                        "This allows an attacker to obtain an<br />\nauthentication<br />\n<br />\nticket.",
                        "This allows an attacker<br />\nto  obtain\tan   authentication&nbsp; ticket."):
            with self.subTest(details):
                self.assertEqual(self.problems(self.advisory(details), {"qemu-server": "9.2.2"}),
                                 {"PSA-2026-00200-1": "Something: may let someone in without the password "
                                                      "(PSA-2026-00200-1)"})

    def test_a_ticket_only_mentioned_stays_silent(self):
        for details in ("The client gets an authentication ticket when it logs in.",
                        "An attacker with a valid authentication ticket could read the task log.",
                        "An attacker could fill the log. Users obtain a login ticket with their password.",
                        "An attacker could get the number of a support ticket.",
                        "An attacker could get the log line of a login ticket."):
            with self.subTest(details):
                self.assertEqual(self.problems(self.advisory(details), {"qemu-server": "9.2.2"}), {})

    def test_an_attacker_said_not_to_get_a_ticket_is_told_too(self):
        """One alert too many is better than one missed, so the rule doesn't try to read a "cannot"."""
        text = self.advisory("An attacker cannot obtain an authentication ticket this way.")

        self.assertEqual(self.problems(text, {"qemu-server": "9.2.2"}),
                         {"PSA-2026-00200-1": "Something: may let someone in without the password (PSA-2026-00200-1)"})

    def test_a_hole_in_the_login_package_without_a_cve_is_told_whatever_its_wording(self):
        text = self.advisory("Newlines were stored as they came.",
                             "pve-manager &gt;= 9.2.28<br />\n- libpve-access-control &gt;= 9.2.4")

        self.assertEqual(self.problems(text, {"libpve-access-control": "9.2.2"}),
                         {"PSA-2026-00200-1": "Something: a hole in the login, no CVE number (PSA-2026-00200-1)"})
        self.assertEqual(self.problems(text, {"libpve-access-control": "9.2.4"}), {})

    def test_a_hole_in_the_login_package_is_told_also_with_its_fix_under_fixed(self):
        self.assertEqual(self.problems(LOGIN_PACKAGE_UNDER_FIXED, {"libpve-access-control": "8.1.0"}),
                         {"PSA-2024-00004-1": "LDAP: missing schema validation for synced attributes: "
                                              "a hole in the login, no CVE number (PSA-2024-00004-1)"})
        self.assertEqual(self.problems(LOGIN_PACKAGE_UNDER_FIXED, {"libpve-access-control": "8.1.1"}), {})

    def test_a_login_package_hole_whose_fix_is_not_out_yet_stays_silent(self):
        text = ("<b>Subject</b>: PSA-2026-00200-1: Something<br />\n<b>Packages</b>: libpve-access-control<br />\n"
                "<b>Details</b>: Newlines were stored as they came.<br />\n"
                "<b>Fixed in</b>:<br />\nA second advisory will be published with the fixed versions.")

        self.assertEqual(self.problems(text, {"libpve-access-control": "9.2.2"}), {})

    def test_a_login_package_hole_is_told_while_any_package_it_is_fixed_in_is_old(self):
        text = self.advisory("Newlines were stored as they came.",
                             "libpve-access-control &gt;= 9.2.4<br />\n- pve-manager &gt;= 9.2.28")

        self.assertEqual(self.problems(text, {"libpve-access-control": "9.2.4", "pve-manager": "9.2.24"}),
                         {"PSA-2026-00200-1": "Something: a hole in the login, no CVE number (PSA-2026-00200-1)"})
        self.assertEqual(self.problems(text, {"libpve-access-control": "9.2.4", "pve-manager": "9.2.28"}), {})

    def test_the_same_wording_without_a_cve_in_another_package_stays_silent(self):
        text = self.advisory("Newlines were stored as they came.")

        self.assertEqual(self.problems(text, {"qemu-server": "9.2.2"}), {})

    def test_a_low_scored_cve_in_the_login_package_stays_silent(self):
        text = self.advisory("Newlines were stored as they came (CVE-2026-7777).", "libpve-access-control &gt;= 9.2.4")

        self.assertEqual(self.problems(text, {"libpve-access-control": "9.2.2"},
                                       scores={"CVE-2026-7777": {"score": 4.3, "vector": "NETWORK"}}), {})

    def test_a_cve_in_the_login_package_without_a_score_yet_waits_for_its_score(self):
        text = self.advisory("Newlines were stored as they came (CVE-2026-7777).", "libpve-access-control &gt;= 9.2.4")
        installed = {"libpve-access-control": "9.2.2"}

        self.assertEqual(self.problems(text, installed), {})
        self.assertEqual(self.problems(text, installed, scores={"CVE-2026-7777": {"score": 9.8, "vector": "NETWORK"}}),
                         {"PSA-2026-00200-1": "Something: CVE-2026-7777, CVSS 9.8 over the network (PSA-2026-00200-1)"})

    def test_a_way_to_a_ticket_is_told_also_with_a_low_scored_cve(self):
        text = self.advisory("An attacker could forge a login ticket (CVE-2026-7777).")

        self.assertEqual(self.problems(text, {"qemu-server": "9.2.2"},
                                       scores={"CVE-2026-7777": {"score": 4.3, "vector": "NETWORK"}}),
                         {"PSA-2026-00200-1": "Something: may let someone in without the password (PSA-2026-00200-1)"})

    def test_the_gravest_reason_is_the_one_told(self):
        ticket = "An unauthenticated attacker could forge a login ticket"
        installed = {"libpve-access-control": "9.2.2"}
        fixed = "libpve-access-control &gt;= 9.2.4"

        self.assertEqual(self.problems(self.advisory(f"{ticket} (CVE-2026-7777).", fixed), installed,
                                       exploited={"CVE-2026-7777"}),
                         {"PSA-2026-00200-1": "Something: CVE-2026-7777 is actively exploited (PSA-2026-00200-1)"})
        self.assertEqual(self.problems(self.advisory(f"{ticket}.", fixed), installed),
                         {"PSA-2026-00200-1": "Something: needs no login (PSA-2026-00200-1)"})


class EnvTests(unittest.TestCase):

    def test_read_env_handles_quotes_comments_and_equals_signs(self):
        env = read_env('# a comment\nHA_TOKEN="abc=def"\nPROXMOX_TOKEN=\'x\'\n\nPLAIN=y\n')

        self.assertEqual(env, {"HA_TOKEN": "abc=def", "PROXMOX_TOKEN": "x", "PLAIN": "y"})


class NotifyTests(unittest.TestCase):
    """notify() with the watchdog's .env in a temporary folder and nothing sent."""

    def test_a_notice_goes_to_the_phone_on_the_info_channel(self):
        with tempfile.TemporaryDirectory() as folder:
            env_file = Path(folder) / ".env"
            env_file.write_text("HA_TOKEN=secret\nHA_BASE_URL=http://127.0.0.1:1\n")

            with patch("update_alert.ENV_FILE", env_file), patch("urllib.request.urlopen") as urlopen:
                notify("openssl: CVE-2026-1111 is actively exploited (DSA-6600-1)")

        request = urlopen.call_args.args[0]

        self.assertEqual(request.full_url, "http://127.0.0.1:1/api/services/notify/mobile_app_robins_oneplus_13")
        self.assertEqual(request.get_header("Authorization"), "Bearer secret")
        self.assertEqual(json.loads(request.data), {
            "title": "Proxmox update",
            "message": "openssl: CVE-2026-1111 is actively exploited (DSA-6600-1)",
            "data": {"channel": "Info", "importance": "default"},
        })


class TellTests(unittest.TestCase):

    def test_new_then_quiet_then_reminder(self):
        problems = {"CVE-1": "message"}

        self.assertEqual(to_tell(problems, {}, date(2026, 11, 2)), [("CVE-1", "message")])
        self.assertEqual(to_tell(problems, {"CVE-1": "2026-11-02"}, date(2026, 11, 8)), [])
        self.assertEqual(to_tell(problems, {"CVE-1": "2026-11-02"}, date(2026, 11, 9)), [("CVE-1", "message")])

    def test_long_lists_are_cut(self):
        message = format_message([(str(i), f"line {i}") for i in range(8)])

        self.assertEqual(len(message.splitlines()), 6)
        self.assertTrue(message.endswith("and 3 more"))


class SourceTests(unittest.TestCase):

    def advisories(self, pages):
        with patch("update_alert.fetch", side_effect=pages.__getitem__) as fetch:
            ids = [advisory["id"] for advisory in latest_proxmox_advisories()]

        self.fetched = [call.args[0] for call in fetch.call_args_list]
        return ids

    def test_one_page_is_read_once(self):
        self.assertEqual(self.advisories({PSA_URL: advisory_post(1)}), ["PSA-2026-00001-1"])
        self.assertEqual(self.fetched, [PSA_URL])

    def test_two_pages_are_both_read(self):
        pages = {PSA_URL: '<a href="page-2">2</a>' + advisory_post(1), f"{PSA_URL}page-2": advisory_post(2)}

        self.assertEqual(self.advisories(pages), ["PSA-2026-00001-1", "PSA-2026-00002-1"])
        self.assertEqual(self.fetched, [PSA_URL, f"{PSA_URL}page-2"])

    def test_only_the_last_two_of_many_pages_are_read(self):
        pages = {PSA_URL: '<a href="page-2">2</a><a href="page-3">3</a>' + advisory_post(1),
                 f"{PSA_URL}page-2": advisory_post(2),
                 f"{PSA_URL}page-3": advisory_post(3)}

        self.assertEqual(self.advisories(pages), ["PSA-2026-00002-1", "PSA-2026-00003-1"])

    def test_a_page_without_posts_raises(self):
        with self.assertRaises(RuntimeError):
            self.advisories({PSA_URL: "<html>Oops, something went wrong</html>"})

        with self.assertRaises(RuntimeError):
            self.advisories({PSA_URL: '<a href="page-2">2</a>' + advisory_post(1), f"{PSA_URL}page-2": "<html></html>"})

    def test_a_last_page_of_replies_only_does_not_raise(self):
        pages = {PSA_URL: '<a href="page-2">2</a>' + advisory_post(1), f"{PSA_URL}page-2": post("Thanks!")}

        self.assertEqual(self.advisories(pages), ["PSA-2026-00001-1"])

    def test_a_debian_list_with_nothing_for_the_release_raises(self):
        with self.assertRaises(RuntimeError):
            parse_debian_advisories(DSA_LIST, "forky")


class OfflineTests(unittest.TestCase):
    """A temporary state file, with the host, the web and the phone replaced."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.state_file = self.folder / "state.json"
        self.pages = {KEV_URL: KEV_LIST, DSA_URL: DSA_LIST, PSA_URL: PAGE}
        self.down = set()

        self.replace("update_alert.STATE", new=self.state_file)
        self.replace("update_alert.fetch", side_effect=self.fetch)
        self.read_host = self.replace("update_alert.read_host", return_value=host())
        self.lookup = self.replace("update_alert.lookup_cvss", return_value=None)
        self.notify = self.replace("update_alert.notify")
        self.replace("builtins.print")

    def replace(self, target, **kwargs):
        patcher = patch(target, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def fetch(self, url):
        if url in self.down:
            raise OSError(f"{url} is down")

        return self.pages[url]

    def saved(self):
        return json.loads(self.state_file.read_text())


class CheckTests(OfflineTests):

    def test_all_sources_read_tells_and_prunes(self):
        state = {**load_state(), "told": {"DSA-1-1": "2026-11-01"}}

        check(state, TODAY)

        self.assertEqual(state["told"], {"DSA-6600-1": "2026-11-02", "PSA-2026-00081-1": "2026-11-02"})

    def test_a_failed_forum_still_tells_then_raises_without_pruning(self):
        self.down.add(PSA_URL)
        state = {**load_state(), "told": {"PSA-2026-00081-1": "2026-11-01"}}

        with self.assertRaisesRegex(RuntimeError, "forum"):
            check(state, TODAY)

        self.notify.assert_called_once()
        self.assertIn("CVE-2026-2222", self.notify.call_args.args[0])
        self.assertEqual(state["told"], {"PSA-2026-00081-1": "2026-11-01", "DSA-6600-1": "2026-11-02"})

    def test_the_exploited_list_and_the_debian_list_fail_on_their_own(self):
        for url, name in ((KEV_URL, "exploited"), (DSA_URL, "Debian")):
            with self.subTest(name):
                self.down = {url}
                state = load_state()

                with self.assertRaisesRegex(RuntimeError, name):
                    check(state, TODAY)

                self.assertEqual(list(state["told"]), ["PSA-2026-00081-1"])

    def test_nvd_failing_for_one_cve_stops_neither_the_next_cve_nor_the_alert(self):
        def lookup(cve):
            if cve == "CVE-2026-0001":
                raise OSError("NVD is down")

            return {"score": 5.0, "vector": "LOCAL"}

        self.lookup.side_effect = lookup
        self.pages[PSA_URL] = post("<b>Subject</b>: PSA-2026-00082-1: Something (CVE-2026-0001)")
        state = load_state()

        with self.assertRaisesRegex(RuntimeError, "CVE-2026-0001"):
            check(state, TODAY)

        self.assertIn("CVE-2026-2222", self.notify.call_args.args[0])
        self.assertIn("DSA-6600-1", state["told"])
        self.assertEqual(list(state["scores"]), ["CVE-2026-4444"])

    def test_only_what_the_message_shows_is_marked_told(self):
        problems = {f"key-{i}": f"line {i}" for i in range(MAX_LINES + 2)}
        state = load_state()

        with patch("update_alert.find_problems", return_value=problems):
            check(state, TODAY)
            self.assertEqual(sorted(state["told"]), [f"key-{i}" for i in range(MAX_LINES)])

            check(state, TODAY + timedelta(days=1))

        self.assertIn(f"line {MAX_LINES}", self.notify.call_args.args[0])
        self.assertEqual(len(state["told"]), MAX_LINES + 2)


class MainTests(OfflineTests):
    """Day 0 is the first failure; a day's number is how many days the check has failed for."""

    def setUp(self):
        super().setUp()
        self.read_host.side_effect = OSError("no route to host")

    def run_on_day(self, day):
        return main(TODAY + timedelta(days=day))

    def test_quiet_until_day_3_then_tells_once(self):
        for day in range(3):
            self.assertEqual(self.run_on_day(day), 1)

        self.notify.assert_not_called()

        self.run_on_day(3)
        self.run_on_day(4)

        self.notify.assert_called_once()
        self.assertIn("3 days: no route to host", self.notify.call_args.args[0])
        self.assertEqual(self.saved()["failed_since"], "2026-11-02")

    def test_a_gap_over_day_3_still_tells(self):
        self.run_on_day(0)
        self.run_on_day(2)
        self.notify.assert_not_called()

        self.run_on_day(4)

        self.notify.assert_called_once()
        self.assertIn("4 days", self.notify.call_args.args[0])

    def test_a_failing_notify_keeps_state_and_retries(self):
        self.run_on_day(0)
        self.notify.side_effect = OSError("Home Assistant is down")

        self.assertEqual(self.run_on_day(3), 1)
        self.assertEqual(self.saved()["failed_since"], "2026-11-02")
        self.assertFalse(self.saved()["failure_told"])

        self.notify.side_effect = None
        self.run_on_day(4)
        self.assertTrue(self.saved()["failure_told"])
        self.assertEqual(self.notify.call_count, 2)

        self.run_on_day(5)
        self.assertEqual(self.notify.call_count, 2)

    def test_success_clears_the_failure(self):
        self.run_on_day(0)
        self.run_on_day(3)
        self.assertTrue(self.saved()["failure_told"])

        self.read_host.side_effect = None

        self.assertEqual(self.run_on_day(4), 0)
        self.assertIsNone(self.saved()["failed_since"])
        self.assertFalse(self.saved()["failure_told"])

    def test_a_partly_failed_run_counts_as_failed_and_keeps_what_it_told(self):
        self.read_host.side_effect = None
        self.down.add(PSA_URL)

        self.assertEqual(self.run_on_day(0), 1)
        self.assertEqual(self.saved()["failed_since"], "2026-11-02")
        self.assertIn("DSA-6600-1", self.saved()["told"])


class StateTests(OfflineTests):

    DEFAULTS = {"told": {}, "scores": {}, "failed_since": None, "failure_told": False}

    def test_no_file_gives_defaults(self):
        self.assertEqual(load_state(), self.DEFAULTS)

    def test_a_bad_file_gives_defaults(self):
        for text in ('{"told": {"DS', "", "[]", "null"):
            with self.subTest(text):
                self.state_file.write_text(text)
                self.assertEqual(load_state(), self.DEFAULTS)

    def test_a_file_from_before_failure_told_gets_the_default(self):
        self.state_file.write_text('{"told": {"DSA-1-1": "2026-11-01"}}')
        state = load_state()

        self.assertEqual(state["told"], {"DSA-1-1": "2026-11-01"})
        self.assertFalse(state["failure_told"])

    def test_a_bad_file_does_not_stop_a_run(self):
        self.state_file.write_text('{"told": {"DS')
        self.read_host.side_effect = None

        self.assertEqual(main(TODAY), 0)
        self.assertIn("DSA-6600-1", self.saved()["told"])

    def test_saving_replaces_the_file_and_leaves_no_temporary_one(self):
        self.state_file.write_text("old")

        save_state({"told": {"DSA-1-1": "2026-11-01"}})

        self.assertEqual(self.saved(), {"told": {"DSA-1-1": "2026-11-01"}})
        self.assertEqual(list(self.folder.iterdir()), [self.state_file])


if __name__ == "__main__":
    unittest.main()
