# SPDX-License-Identifier: MIT
"""Validate the compiled UI and XML as one part of the offline installation."""
from pathlib import Path
from xml.etree import ElementTree as ET
import runpy
import unittest

HERE=Path(__file__).resolve().parents[1]/'tools/boot-menu'
check=runpy.run_path(str(HERE/'input-pair.py'))['joint_actions']


class JointPair(unittest.TestCase):
    def test_joint(self):
        review='''<page name="yudi_combined_review">
  <text>
    <text>YUDI_PRIVATE_OPERATION</text>
  </text>
  <text>
    <text>YUDI_PRIVATE_NAME</text>
  </text>
  <text>
    <text>YUDI_PRIVATE_CODE</text>
  </text>
  <text>
    <text>YUDI_WIFI_LABEL</text>
  </text>
  <text>
    <text>YUDI_WIFI_DETAIL</text>
  </text>
  <button>
    <action function="yudiHost">combined_previous</action>
  </button>
  <button>
    <action function="yudiHost">combined_next</action>
  </button>
  <slider>
    <action function="yudiHost">combined_accept</action>
  </slider>
</page>'''
        xml="""<pages><page name="yudi_pick_review"><button>
            <action function="yudiHost">combined_scan</action></button></page>"""+review+"</pages>"
        markers=b'yudi_combined_review combined_scan combined_previous combined_next combined_accept'
        self.assertEqual(check(ET.fromstring('<pages/>'), b'', True),[])
        self.assertEqual(len(check(ET.fromstring(xml),markers,True)),4)
        for name in markers.split():
            with self.assertRaises(ValueError):
                check(ET.fromstring(xml),markers.replace(name,b''),True)
        for name in markers.split()+[b'YUDI_PRIVATE_CODE',b'YUDI_WIFI_LABEL',b'YUDI_PRIVATE_NAME']:
            with self.assertRaises(ValueError):
                check(ET.fromstring(xml.replace(name.decode(),'start')),markers,True)
        with self.assertRaises(ValueError):
            check(ET.fromstring(xml),markers,False)


if __name__=='__main__':
    unittest.main()
