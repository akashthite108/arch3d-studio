# Copyright (c) 2026 Akash Thite. All rights reserved.
# Proprietary and confidential. Unauthorised copying, use or distribution is prohibited. See LICENSE.
import ezdxf

doc = ezdxf.new("R2018")
doc.header["$INSUNITS"] = 4  # 4 = Millimeters
msp = doc.modelspace()

def add_wall_rect(x1, y1, x2, y2):
    msp.add_lwpolyline(
        [(x1, y1), (x2, y1), (x2, y2), (x1, y2)],
        close=True,
        dxfattribs={"layer": "WALLS"}
    )

# Outer shell: 10000mm x 8000mm, 230mm wall thickness
add_wall_rect(0, 0, 10000, 230)          # Bottom wall
add_wall_rect(0, 7770, 10000, 8000)      # Top wall
add_wall_rect(0, 230, 230, 7770)         # Left wall
add_wall_rect(9770, 230, 10000, 7770)    # Right wall

# Inner partition wall: 115mm thick at X=5000mm with a 1000mm door opening
add_wall_rect(5000, 230, 5115, 3500)     # Lower segment
add_wall_rect(5000, 4500, 5115, 7770)    # Upper segment

doc.saveas("sample_layout.dxf")
print("Created sample_layout.dxf (Exact 10.000m x 8.000m)")